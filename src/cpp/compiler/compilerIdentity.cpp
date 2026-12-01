#include "compilerIdentity.h"
#include "llvm/ADT/StringExtras.h"
#include "llvm/Object/BuildID.h"
#include "llvm/Object/MachO.h"
#include "llvm/Object/MachOUniversal.h"
#include "llvm/Object/ObjectFile.h"
#include "llvm/Support/MemoryBufferRef.h"

llvm::Expected<std::optional<std::string>>
compilerObjectBuildIdentity(llvm::MemoryBufferRef bytes, const llvm::Triple &process) {

	auto binary = llvm::object::createBinary(bytes);
	if (!binary)
		return binary.takeError();
	std::unique_ptr<llvm::object::MachOObjectFile> selected;
	auto *object = llvm::dyn_cast<llvm::object::ObjectFile>(binary->get());
	if (auto *universal = llvm::dyn_cast<llvm::object::MachOUniversalBinary>(binary->get())) {
		auto cpu = llvm::MachO::getCPUType(process);
		if (!cpu)
			return cpu.takeError();
		auto subtype = llvm::MachO::getCPUSubType(process);
		if (!subtype)
			return subtype.takeError();
		for (const auto &slice : universal->objects()) {
			if (slice.getCPUType() != *cpu || slice.getCPUSubType() != *subtype)
				continue;
			if (selected)
				return llvm::createStringError("compiler contains duplicate process architectures");
			auto candidate = slice.getAsObjectFile();
			if (!candidate)
				return candidate.takeError();
			selected = std::move(*candidate);
		}
		if (!selected)
			return llvm::createStringError("compiler does not contain its process architecture");
		object = selected.get();
	}
	if (!object)
		return llvm::createStringError("compiler executable is not an object file");
	llvm::object::BuildIDRef identity = llvm::object::getBuildID(object);
	if (!identity.empty())
		return "build-id:" + llvm::toHex(identity, true);
	if (auto *mach = llvm::dyn_cast<llvm::object::MachOObjectFile>(object))
		if (auto uuid = mach->getUuid(); !uuid.empty())
			return "mach-uuid:" + llvm::toHex(uuid, true);
	return std::optional<std::string>{};
}
