#pragma once
#include "llvm/Support/Error.h"
#include <optional>
#include <string>

namespace llvm {
class MemoryBufferRef;
class Triple;
} // namespace llvm

llvm::Expected<std::optional<std::string>>
compilerObjectBuildIdentity(llvm::MemoryBufferRef bytes, const llvm::Triple &process);
