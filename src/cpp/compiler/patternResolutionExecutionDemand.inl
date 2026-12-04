bool ParseContext::hasPendingExecutionMatches(const Section *scope) const {
	if (pendingExecutionMatches.empty())
		return false;
	for (; scope; scope = scope->parent)
		if (pendingExecutionMatches.contains(scope))
			return true;
	return false;
}

bool ParseContext::hasIncompleteMatching(const Section *owner) const {
	return hasPendingBodyMatches(owner) || pendingExecutionMatchCounts.contains(owner);
}

// Match references can turn identifier tokens into lexical variable uses. Separate
// regions only if their bindings cannot share a name with an enclosing scope.
// Section headers and definitions are handled before executable syntax is queued.
static void includeExecutionBindingNames(Section &scope, std::unordered_set<std::string> &names, bool unmatched) {
	auto include = [&](std::string_view spelling) {
		for (const PatternElement &element : getPatternElements(spelling))
			if (element.type == PatternElement::Type::VariableLike)
				names.insert(element.text);
	};
	for (const auto &[name, _] : scope.variableReferences)
		include(name);
	for (const auto &[name, _] : scope.explicitVariableDeclarations)
		include(name);
	for (const PatternReference *reference : scope.patternReferences)
		if (unmatched || !reference->resolved)
			for (const PatternElement &element : reference->patternElements)
				if (element.type == PatternElement::Type::VariableLike)
					names.insert(element.text);
}

static bool requiresCompleteProjectSourceCheck(const ParseContext &context, const lsp::SourceFile &source) {
	return source.canonicalPath == context.mainSourceFile->canonicalPath ||
		   (!source.isInternal && !isInstalledPackageSource(source.canonicalPath));
}

static bool hasIndependentExecutionBindings(ParseContext &context, Section &section, Section &owner) {
	std::unordered_set<std::string> outer;
	for (Section *scope = section.parent; scope; scope = scope->parent) {
		includeExecutionBindingNames(*scope, outer, scope == context.mainSection);
		if (scope == &owner)
			break;
	}
	if (&owner == context.mainSection)
		for (const std::string &name : context.declaredGlobalVariables)
			for (const PatternElement &element : getPatternElements(name))
				if (element.type == PatternElement::Type::VariableLike)
					outer.insert(element.text);
	std::unordered_set<std::string> local;
	const bool checkProjectSources = &owner == context.mainSection && context.options.bodyCheckMode == BodyCheckMode::Project;
	return section.forEachExecutionSection([&](Section *scope) {
		if (!scope->globalVariables.empty() || scope->type == SectionType::ScopeRules ||
			!scope->explicitVariableDeclarations.empty() || std::ranges::any_of(scope->children, [](Section *child) {
			return !child->runsInEnclosingBody();
		}))
			return false;
		if (checkProjectSources && std::ranges::any_of(scope->codeLines, [&](const CodeLine *line) {
			return requiresCompleteProjectSourceCheck(context, *line->sourceFile);
		}))
			return false;
		includeExecutionBindingNames(*scope, local, true);
		return std::ranges::none_of(local, [&](const std::string &name) {
			return outer.contains(name);
		});
	});
}

static void
deferExecutionUnits(ParseContext &context, Section &owner, Section &boundary, std::list<PatternReference *> &references) {
	if (context.options.bodyCheckMode == BodyCheckMode::All)
		return;
	std::unordered_map<Section *, Section *> selected;
	std::unordered_map<Section *, bool> independent;
	for (auto next = references.begin(); next != references.end();) {
		auto current = next++;
		PatternReference *reference = *current;
		if (reference->purpose != PatternReference::Purpose::Expression || reference->range().line->sectionOpening)
			continue;
		Section *scope = reference->range().section();
		auto [found, fresh] = selected.try_emplace(scope, nullptr);
		if (fresh) {
			for (Section *candidate = scope; candidate != &boundary; candidate = candidate->parent) {
				if (candidate->type != SectionType::Custom || !candidate->runsInEnclosingBody())
					continue;
				auto [proof, inserted] = independent.try_emplace(candidate);
				if (inserted)
					proof->second = hasIndependentExecutionBindings(context, *candidate, owner);
				if (proof->second)
					found->second = candidate;
			}
		}
		if (Section *region = found->second) {
			auto [unit, inserted] = context.pendingExecutionMatches.try_emplace(region);
			if (inserted)
				context.pendingExecutionMatchCounts[&owner]++;
			unit->second.splice(unit->second.end(), references, current);
		}
	}
}

static bool
resolveExecutionMatches(ParseContext &context, Section &owner, Section &boundary, std::list<PatternReference *> &references) {
	// Resolve unconditional statements first so a nested region is compared
	// with actual enclosing variables wherever those statements are ready.
	std::list<PatternReference *> direct;
	for (auto next = references.begin(); next != references.end();) {
		auto current = next++;
		Section *scope = (*current)->range().section();
		while (scope != &boundary && scope->type != SectionType::Custom)
			scope = scope->parent;
		if (scope == &boundary)
			direct.splice(direct.end(), references, current);
	}
	context.bodyReferencesMatchedOnDemand += direct.size();
	bool valid = resolveBodyMatches(context, direct);
	if (references.empty())
		return valid;
	deferExecutionUnits(context, owner, boundary, references);
	context.bodyReferencesMatchedOnDemand += references.size();
	return resolveBodyMatches(context, references) && valid;
}

static void resumeGlobalDataBodies(ParseContext &context, std::list<PatternReference *> &references) {
	auto root = context.pendingExecutionMatchCounts.find(context.mainSection);
	if (root == context.pendingExecutionMatchCounts.end())
		return;
	auto noDataBody = [&](Section *scope) {
		if (scope->type != SectionType::Custom)
			return true;
		auto definitions = context.sourceDefinitions(scope->openingLine);
		return std::ranges::none_of(definitions, [](const PatternDefinition *definition) {
			return definition->section->dataSection != nullptr;
		});
	};
	bool hasDataBodies = std::ranges::any_of(context.pendingExecutionMatches, [&](const auto &entry) {
		Section *region = const_cast<Section *>(entry.first);
		for (Section *scope = region->parent; scope != context.mainSection; scope = scope->parent)
			if (!noDataBody(scope))
				return true;
		return !region->forEachExecutionSection(noDataBody);
	});
	if (hasDataBodies) {
		for (auto &[region, held] : context.pendingExecutionMatches)
			references.splice(references.end(), held);
		context.pendingExecutionMatches.clear();
		context.pendingExecutionMatchCounts.erase(root);
		references.sort(referenceComesBefore);
	}
}

static void expandMatchedExecutionScopes(ParseContext &context, Section &region) {
	region.forEachExecutionSection([&](Section *scope) {
		if (!context.hasPendingExecutionMatches(scope))
			for (CodeLine *line : scope->codeLines)
				if (line->expression.materialized())
					expandExpression(line->expression, scope);
		return true;
	});
}

bool ParseContext::matchExecutionOnDemand(Section *section) {
	if (section->parent && hasPendingExecutionMatches(section->parent) && !matchExecutionOnDemand(section->parent))
		return false;
	auto unit = pendingExecutionMatches.find(section);
	if (unit == pendingExecutionMatches.end())
		return !failedBodyMatches.contains(section);
	requireCompilerInvariant(sourceSyntaxResolutionComplete, "execution section demanded before precedence was settled");
	auto references = std::move(unit->second);
	pendingExecutionMatches.erase(unit);
	Section *owner = section;
	while (owner->patternDefinitions.empty() && owner != mainSection)
		owner = owner->parent;
	size_t &remaining = pendingExecutionMatchCounts.at(owner);
	if (--remaining == 0)
		pendingExecutionMatchCounts.erase(owner);
	size_t originalDiagnostics = diagnostics.size();
	llvm::SaveAndRestore<bool> matching(matchingBodyOnDemand, true);
	if (!resolveExecutionMatches(*this, *owner, *section, references))
		return retainMatchFailure(*this, section, originalDiagnostics);
	expandMatchedExecutionScopes(*this, *section);
	materializeIndependentExecutionBindings(*this, section);
	for (const auto &[observer, publish] : bodyBindingObservers) {
		(void)observer;
		publish(*section);
	}
	if (owner != mainSection && publishMatchedBody)
		publishMatchedBody(*owner);
	return true;
}
