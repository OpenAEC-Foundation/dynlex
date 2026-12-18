// Walk the same canonical paths as the matcher. Reaching a visible endpoint
// matters: a literal prefix can be shared with a file-private overload.
struct PatternSnippet {
	std::string label;
	std::string insertion;
	unsigned fields = 0;
	size_t firstField = 0;
	bool literalAfterField = false;

	void literal(std::string_view text) {
		label += text;
		for (char c : text) {
			if (c == '$' || c == '}' || c == '\\')
				insertion += '\\';
			insertion += c;
			if (fields && !std::isspace(static_cast<unsigned char>(c)))
				literalAfterField = true;
		}
	}

	void argument() {
		if (!fields)
			firstField = label.size();
		label += "{}";
		insertion += "$" + std::to_string(++fields);
	}
};

void collectPatternCompletions(
	PatternTreeNode *start, std::string_view literal, std::string_view ordinary, SectionType type,
	const CompletionContext &context, const SourceFile &source, std::string_view sortPrefix, const Range &replacement,
	std::vector<CompletionItem> &items, std::set<std::string> &seen
) {
	const bool section = type == SectionType::Section;
	// Bound expansion of patterns with many independent choices. Visit short
	// paths first and use a stable order even when the trie was rebuilt.
	std::deque<std::pair<PatternTreeNode *, PatternSnippet>> pending;
	PatternSnippet initial;
	initial.literal(literal);
	pending.emplace_back(start, std::move(initial));
	unsigned remaining = 256;
	while (!pending.empty() && remaining > 0) {
		--remaining;
		auto [node, snippet] = std::move(pending.front());
		pending.pop_front();
		if (snippet.label.size() > 96)
			continue;

		// A choice between an argument and another word ends the ordinary
		// token edit. Offer the longer literal paths alongside that edit.
		if (!snippet.fields && snippet.label.find(' ') < snippet.label.size() - 1 &&
			(nodeAcceptsArgument(node, source) || nodeHasVisibleDefinition(node, source))) {
			std::string label = snippet.label;
			if (label.back() == ' ')
				label.pop_back();
			if (snippet.label != ordinary)
				addCompletionItem(
					items, seen, label, CompletionItemKind::Keyword, "pattern phrase", snippet.label,
					std::string(sortPrefix) + "2" + label, TextEdit{replacement, snippet.label}
				);
		}

		if (snippet.fields && (section || snippet.literalAfterField) && nodeHasVisibleDefinition(node, source)) {
			PatternSnippet edit = snippet;
			if (section)
				edit.literal(syntaxConfigForSourceFile(*context.parseContext, &source).sectionOpener);
			edit.insertion += "$0";
			// Prefer a short section header, then fewer fields and more saved
			// literal characters. Keep ordinary function completions available.
			std::string rank = section ? "0_1" : "0_3";
			rank += std::to_string(snippet.fields);
			rank += std::to_string(100 + snippet.firstField);
			rank += std::to_string(199 - snippet.label.size());
			addCompletionItem(
				items, seen, snippet.label, CompletionItemKind::Snippet, section ? "section pattern" : "function pattern",
				edit.insertion, rank + snippet.label, TextEdit{replacement, edit.insertion}
			);
		}

		if (context.snippets && snippet.fields < 9) {
			for (PatternTreeNode *child : {node->argumentChild, node->argumentPackChild}) {
				if (child) {
					auto next = snippet;
					next.argument();
					pending.emplace_back(child, std::move(next));
				}
			}
		}
		std::vector<std::pair<std::string_view, PatternTreeNode *>> literals(
			node->literalChildren.begin(), node->literalChildren.end()
		);
		std::sort(literals.begin(), literals.end());
		for (const auto &[text, child] : literals) {
			auto next = snippet;
			next.literal(text);
			pending.emplace_back(child, std::move(next));
		}
	}
}
