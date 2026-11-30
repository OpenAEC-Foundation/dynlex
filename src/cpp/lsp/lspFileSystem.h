#pragma once
#include "fileSystem.h"
#include "textDocument.h"
#include <memory>
#include <unordered_map>

namespace lsp {

const TextDocument *findOpenDocumentForSource(
	const std::unordered_map<std::string, std::unique_ptr<TextDocument>> &documents, const std::string &sourceKey
);

// Open editor documents are copied into immutable snapshots owned for this
// compilation context, keyed by canonical file identity. Open aliases must agree
// on their content. Files which are not open are owned by the local cache.
class LspFileSystem : public FileSystem {
  public:
	LspFileSystem(std::unordered_map<std::string, std::unique_ptr<TextDocument>> &documents) : documents(documents) {}

	SourceFile *getFile(const std::string &path, FileReadPurpose purpose = FileReadPurpose::Source) override;

  private:
	std::unordered_map<std::string, std::unique_ptr<TextDocument>> &documents;
	std::unordered_map<std::string, std::unique_ptr<SourceFile>> openFileSnapshots;
	LocalFileSystem localFs;

	SourceFile *snapshot(const TextDocument &document);
};

} // namespace lsp
