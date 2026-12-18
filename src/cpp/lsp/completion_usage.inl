// Reuse a concrete statement only if its spelling still reaches a visible
// endpoint. Bind arguments to in-scope names or integers, never copied
// strings, arbitrary expressions or names from another scope.
bool matchesObservedPattern(
	PatternTreeNode *node, const SourceFile &source, const std::set<std::string> &names,
	const std::vector<PatternElement> &tokens, size_t index, unsigned &budget, std::string &shape
) {
	if (!budget)
		return false;
	--budget;
	if (index == tokens.size())
		return nodeHasVisibleDefinition(node, source);
	const auto &word = tokens[index];
	size_t saved = shape.size();
	auto literal = node->literalChildren.find(word.text);
	if (literal != node->literalChildren.end()) {
		shape += word.text;
		if (matchesObservedPattern(literal->second, source, names, tokens, index + 1, budget, shape))
			return true;
		shape.resize(saved);
	}
	if (word.type != PatternElement::VariableLike || (!node->argumentChild && !node->argumentPackChild))
		return false;
	shape += "{}";
	std::string name;
	for (size_t end = index; end < tokens.size() && budget; end += 2) {
		if (end > index) {
			if (tokens[end - 1].text != " " || tokens[end].type != PatternElement::VariableLike)
				break;
			name += ' ';
		}
		name += tokens[end].text;
		if (!names.contains(name) && name.find_first_not_of("0123456789") != std::string::npos)
			continue;
		for (auto *child : {node->argumentChild, node->argumentPackChild})
			if (child && matchesObservedPattern(child, source, names, tokens, end + 1, budget, shape))
				return true;
	}
	shape.resize(saved);
	return false;
}

void applyDocumentUsage(
	const CompletionContext &context, const std::string &prefix, const SyntaxConfig &syntax, std::vector<CompletionItem> &items,
	std::set<std::string> &seen
) {
	const SourceFile &document = *context.document;
	const size_t start = prefix.find_last_of(' ') + 1;
	std::string_view partial = std::string_view(prefix).substr(start);
	// A substitution before an existing suffix must only replace the inner
	// expression. Require an actual argument frontier and the same suffix.
	std::string_view suffix;
	if (context.beforeSuffix) {
		suffix = document.getLine(context.line).substr(context.character);
		if (!start || !suffix.starts_with(' ') || suffix.size() > 96)
			return;
	}
	// Bound work independently of file length. Sample both sides of the caret
	// and skip the active draft, even when it happens to be a complete call.
	std::map<std::string, int> lines;
	size_t bytes = 16384;
	for (int distance = 1; distance <= 128 && bytes; ++distance) {
		for (int row : {context.line - distance, context.line + distance}) {
			if (row < 0 || row >= document.lineCount())
				continue;
			auto line = document.getLine(row);
			if (line.size() > 512 || line.size() > bytes)
				continue;
			bytes -= line.size();
			auto first = line.find_first_not_of(" \t");
			if (first == line.npos || line[first] != prefix.front())
				continue;
			auto text = normalizeCompletionWhitespace(line.substr(0, findCommentStart(line, syntax.commentPrefix)));
			if (auto opener = findTopLevelSectionOpener(text, syntax.sectionOpener))
				text.resize(opener->offset + syntax.sectionOpener.size());
			if (text.ends_with(' '))
				text.pop_back();
			if (text.size() < prefix.size() + suffix.size() || !text.starts_with(prefix) || !text.ends_with(suffix))
				continue;
			text.resize(text.size() - suffix.size());
			++lines[text];
		}
	}
	if (lines.empty())
		return;

	auto usageKey = [](int count, size_t length) {
		// Higher frequency wins. Break ties by the number of characters saved.
		return std::to_string(999 - count) + std::to_string(999 - std::min<size_t>(length, 512));
	};
	const auto names = visibleVariableNames(context);
	const SourceFile &source = *completionSourceFile(context);
	bool inner = context.beforeSuffix && std::any_of(items.begin(), items.end(), [](const auto &item) {
		return item.kind == CompletionItemKind::Snippet || (item.sortText && item.sortText->starts_with("1_"));
	});
	std::map<std::string, int> shapes;
	unsigned budget = 512;
	for (const auto &[line, count] : lines) {
		if ((!inner && context.beforeSuffix) || line.size() > 96 || line.size() <= prefix.size() + 1 || !budget)
			continue;
		bool section = line.ends_with(syntax.sectionOpener);
		auto type = section ? SectionType::Section : SectionType::Function;
		auto *root = context.parseContext->patternTrees[static_cast<int>(type)];
		std::string label = line.substr(0, section ? line.size() - syntax.sectionOpener.size() : line.size());
		std::string_view pattern = std::string_view(label).substr(inner ? start : 0);
		std::string shape;
		if (!matchesObservedPattern(root, source, names, getPatternElements(pattern), 0, budget, shape) || shape == pattern ||
			label.size() <= start)
			continue;
		shapes[shape] += count;
		if (count < 2)
			continue;
		auto replacement = makeRange(context.line, context.character - static_cast<int>(partial.size()), context.character);
		auto edit = line.substr(start);
		addCompletionItem(
			items, seen, label.substr(start), CompletionItemKind::Text, "repeated in this file", edit,
			"0_00" + usageKey(count, edit.size()) + edit, TextEdit{replacement, edit}, false
		);
	}
	for (auto &item : items) {
		if (!item.textEdit || item.kind == CompletionItemKind::Text)
			continue;
		std::string_view spelling = item.label;
		if (spelling.ends_with(' '))
			spelling.remove_suffix(1);
		if (spelling.empty() || !spelling.starts_with(partial))
			continue;
		int count = 0;
		if (item.kind == CompletionItemKind::Snippet) {
			auto match = shapes.find(item.label);
			if (match != shapes.end())
				count = match->second;
		} else {
			for (const auto &[line, uses] : lines) {
				auto rest = std::string_view(line).substr(start);
				if (rest.starts_with(spelling) && (rest.size() == spelling.size() || rest[spelling.size()] == ' '))
					count += uses;
			}
		}
		if (count >= 2)
			item.sortText = "0_01" + usageKey(count, spelling.size()) + item.label;
	}
}
