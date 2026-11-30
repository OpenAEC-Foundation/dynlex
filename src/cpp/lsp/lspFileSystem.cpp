#include "lspFileSystem.h"
#include "sourceIdentity.h"
#include <stdexcept>

namespace lsp {

SourceFile *LspFileSystem::snapshot(const TextDocument &document) {
	auto [it, inserted] = openFileSnapshots.try_emplace(document.canonicalPath, nullptr);
	if (inserted)
		it->second = std::make_unique<SourceFile>(document.uri, document.content);
	return it->second.get();
}

const TextDocument *findOpenDocumentForSource(
	const std::unordered_map<std::string, std::unique_ptr<TextDocument>> &documents, const std::string &sourceKey
) {
	const TextDocument *selected = nullptr;
	for (const auto &[_, document] : documents) {
		if (document->canonicalPath != sourceKey)
			continue;
		if (selected && selected->content != document->content)
			throw std::runtime_error("Conflicting editor contents for source: " + sourceKey);
		if (!selected || document->uri < selected->uri)
			selected = document.get();
	}
	return selected;
}

SourceFile *LspFileSystem::getFile(const std::string &path, FileReadPurpose purpose) {
	const std::string key = canonicalSourceKey(path);
	if (auto prior = openFileSnapshots.find(key); prior != openFileSnapshots.end())
		return prior->second.get();
	if (const TextDocument *selected = findOpenDocumentForSource(documents, key))
		return snapshot(*selected);

	return localFs.getFile(path, purpose);
}

} // namespace lsp
