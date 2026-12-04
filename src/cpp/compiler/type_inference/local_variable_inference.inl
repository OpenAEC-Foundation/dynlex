struct ScopedSectionLocalVariableState {
	struct Entry {
		Variable *variable;
		DataType type;
		Range typeOriginRange;
		std::string typeOriginFloatLiteralReplacement;
	};
	std::vector<Entry> entries;
	std::unordered_set<Variable *> observed;
	ParseContext *observingContext = nullptr;

	explicit ScopedSectionLocalVariableState(ParseContext &context, Section *section) {
		if (context.demandBodyResolution)
			context.demandBodyResolution(section);
		if (context.hasIncompleteMatching(section)) {
			observingContext = &context;
			context.bodyBindingObservers[this] = [this, section](Section &region) {
				if (region.isDescendantOf(section))
					save(region);
			};
		}
		save(*section);
	}

	~ScopedSectionLocalVariableState() {
		if (observingContext)
			observingContext->bodyBindingObservers.erase(this);
		for (const Entry &entry : entries) {
			entry.variable->type = entry.type;
			entry.variable->typeOriginRange = entry.typeOriginRange;
			entry.variable->typeOriginFloatLiteralReplacement = entry.typeOriginFloatLiteralReplacement;
		}
	}

  private:
	void save(Section &section) {
		section.forEachExecutionSection([&](Section *current) {
			for (const auto &[name, variable] : current->variables) {
				(void)name;
				if (!variable || variable->isGlobal || (observingContext && !observed.insert(variable).second))
					continue;
				entries.push_back(
					{variable, variable->type, variable->typeOriginRange, variable->typeOriginFloatLiteralReplacement}
				);
			}
			return true;
		});
	}
};

static bool validateLocalVariableTypes(Section *section, InstantiatedSectionBody &body, InferenceContext &context) {
	requireCompilerInvariant(body.sourceSection == section, "local validation has the wrong function body");
	auto visit = [&](auto &&self, const InstantiatedSectionBody &current) -> bool {
		// Lexical bindings can be known in an execution section for which
		// this particular instantiation never needed a line-expression tree.
		if (current.awaitingExecutionMatches)
			return true;
		for (const auto &[name, variable] : current.sourceSection->variables) {
			if (variable->type.isDeduced())
				continue;
			Expression *statement = variable->definition->range.line->expression;
			// An omitted capture has no executable declaration. Unreachable
			// branches likewise need no storage or runtime type.
			if (!statement)
				continue;
			Expression *inferred = body.findCloneOf(statement);
			requireCompilerInvariant(inferred, "local variable declaration is missing from its instantiated body");
			if (!inferred->executionFallsThrough.has_value())
				continue;
			context.fail(
				Diagnostic(
					context.parseContext, Diagnostic::Level::Error, "variable has no type", variable->definition->range, "name",
					name
				),
				1, false
			);
			return false;
		}
		for (const auto &child : current.childBodies)
			if (child->sourceSection->runsInEnclosingBody() && !self(self, *child))
				return false;
		return true;
	};
	return visit(visit, body);
}
