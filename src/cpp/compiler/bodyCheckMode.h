#pragma once

#include <array>
#include <cstddef>
#include <optional>
#include <string_view>

enum class BodyCheckMode { Needed, Project, All };

inline constexpr std::array<std::string_view, 3> bodyCheckModeNames{"needed", "project", "all"};

inline std::string_view bodyCheckModeName(BodyCheckMode mode) { return bodyCheckModeNames.at(static_cast<std::size_t>(mode)); }

inline std::optional<BodyCheckMode> parseBodyCheckMode(std::string_view name) {
	for (std::size_t index = 0; index < bodyCheckModeNames.size(); index++)
		if (bodyCheckModeNames[index] == name)
			return static_cast<BodyCheckMode>(index);
	return std::nullopt;
}
