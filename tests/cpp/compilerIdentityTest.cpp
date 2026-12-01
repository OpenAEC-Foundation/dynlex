#include "compiler/compilerIdentity.h"
#include "llvm/BinaryFormat/MachO.h"
#include "llvm/Support/MemoryBufferRef.h"
#include "llvm/TargetParser/Triple.h"
#include <initializer_list>
#include <iostream>
#include <string>

namespace {
int failures = 0;
void expect(bool condition, const char *message) {
	if (!condition) {
		std::cerr << message << '\n';
		failures++;
	}
}

void append32(std::string &bytes, uint32_t value, bool bigEndian = false) {
	for (unsigned index = 0; index < 4; index++)
		bytes.push_back(static_cast<char>(value >> (8 * (bigEndian ? 3 - index : index))));
}

std::string thin(uint32_t cpu, uint32_t subtype, unsigned uuidStart, bool hasUuid = true) {
	std::string bytes;
	for (uint32_t value : std::initializer_list<uint32_t>{
			 llvm::MachO::MH_MAGIC_64, cpu, subtype, llvm::MachO::MH_EXECUTE, hasUuid ? 1U : 0U, hasUuid ? 24U : 0U, 0U, 0U
		 })
		append32(bytes, value);
	if (hasUuid) {
		append32(bytes, llvm::MachO::LC_UUID);
		append32(bytes, 24);
		for (unsigned index = 0; index < 16; index++)
			bytes.push_back(static_cast<char>(uuidStart + index));
	}
	return bytes;
}

std::string universal(const std::string &x64, const std::string &arm64) {
	std::string bytes;
	append32(bytes, llvm::MachO::FAT_MAGIC, true);
	append32(bytes, 2, true);
	for (uint32_t value : std::initializer_list<uint32_t>{
			 llvm::MachO::CPU_TYPE_X86_64, llvm::MachO::CPU_SUBTYPE_X86_64_ALL, 4096U, static_cast<uint32_t>(x64.size()), 12U,
			 llvm::MachO::CPU_TYPE_ARM64, llvm::MachO::CPU_SUBTYPE_ARM64_ALL, 8192U, static_cast<uint32_t>(arm64.size()), 12U
		 })
		append32(bytes, value, true);
	bytes.resize(4096);
	bytes += x64;
	bytes.resize(8192);
	bytes += arm64;
	return bytes;
}

void expectIdentity(const std::string &bytes, const char *triple, const std::string &expected) {
	auto identity = compilerObjectBuildIdentity(llvm::MemoryBufferRef(bytes, "compiler"), llvm::Triple(triple));
	if (!identity) {
		std::cerr << llvm::toString(identity.takeError()) << '\n';
		expect(false, "A supported compiler executable was rejected");
		return;
	}
	expect(identity->has_value() && **identity == expected, "The linker identity or selected architecture is incorrect");
}
} // namespace

int main() {
	const auto x64 = thin(llvm::MachO::CPU_TYPE_X86_64, llvm::MachO::CPU_SUBTYPE_X86_64_ALL, 1);
	const auto arm64 = thin(llvm::MachO::CPU_TYPE_ARM64, llvm::MachO::CPU_SUBTYPE_ARM64_ALL, 17);
	const std::string x64Identity = "mach-uuid:0102030405060708090a0b0c0d0e0f10";
	const std::string arm64Identity = "mach-uuid:1112131415161718191a1b1c1d1e1f20";
	expectIdentity(x64, "x86_64-apple-darwin", x64Identity);
	expectIdentity(arm64, "arm64-apple-darwin", arm64Identity);
	const auto fat = universal(x64, arm64);
	expectIdentity(fat, "x86_64-apple-darwin", x64Identity);
	expectIdentity(fat, "aarch64-apple-darwin", arm64Identity);
	const auto changedArm = thin(llvm::MachO::CPU_TYPE_ARM64, llvm::MachO::CPU_SUBTYPE_ARM64_ALL, 33);
	expectIdentity(universal(x64, changedArm), "x86_64-apple-darwin", x64Identity);
	expectIdentity(universal(x64, changedArm), "arm64-apple-darwin", "mach-uuid:2122232425262728292a2b2c2d2e2f30");
	auto missing = compilerObjectBuildIdentity(llvm::MemoryBufferRef(fat, "compiler"), llvm::Triple("riscv64-apple-darwin"));
	expect(!missing, "A universal compiler without the process architecture was accepted");
	if (!missing)
		llvm::consumeError(missing.takeError());
	const auto noUuid = thin(llvm::MachO::CPU_TYPE_X86_64, llvm::MachO::CPU_SUBTYPE_X86_64_ALL, 0, false);
	auto absent = compilerObjectBuildIdentity(llvm::MemoryBufferRef(noUuid, "compiler"), llvm::Triple("x86_64-apple-darwin"));
	expect(absent && !absent->has_value(), "An executable without a linker UUID acquired an identity");
	if (!absent)
		llvm::consumeError(absent.takeError());
	auto invalid =
		compilerObjectBuildIdentity(llvm::MemoryBufferRef("invalid", "compiler"), llvm::Triple("x86_64-apple-darwin"));
	expect(!invalid, "An invalid executable was accepted");
	if (!invalid)
		llvm::consumeError(invalid.takeError());
	return failures ? 1 : 0;
}
