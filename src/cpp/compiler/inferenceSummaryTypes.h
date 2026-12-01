#pragma once
#include <nlohmann/json.hpp>
#include <string>
#include <string_view>
#include <utility>

namespace dynlex::incremental {
using Json = nlohmann::json;

// Collectors follow exactly the codec's type edges without constructing records.
// Materializing projections retain the existing cache representation and order.
template <bool Materialize = true, typename Remap> Json remapInferenceValue(const Json &value, const Remap &remap) {
	const auto &kind = value.at(0).get_ref<const std::string &>();
	auto constraint = [&](const Json &identity) {
		Json layouts = Materialize ? Json::array() : Json(nullptr);
		for (const Json &layout : identity.at(1)) {
			Json mapped = remap(layout);
			if constexpr (Materialize)
				layouts.push_back(std::move(mapped));
		}
		if constexpr (Materialize)
			return Json::array({identity.at(0), std::move(layouts)});
		return Json(nullptr);
	};
	if (kind == "type") {
		Json type = remap(value.at(1)), properties = constraint(value.at(2));
		if constexpr (Materialize)
			return Json::array({value.at(0), std::move(type), std::move(properties)});
	} else if (kind == "constraint") {
		Json properties = constraint(value.at(1));
		if constexpr (Materialize)
			return Json::array({value.at(0), std::move(properties)});
	} else if (kind == "function") {
		Json arguments = Materialize ? Json::array() : Json(nullptr);
		for (const Json &type : value.at(4)) {
			Json mapped = remap(type);
			if constexpr (Materialize)
				arguments.push_back(std::move(mapped));
		}
		Json result = remap(value.at(5));
		if constexpr (Materialize)
			return Json::array({value.at(0), value.at(1), value.at(2), value.at(3), std::move(arguments), std::move(result)});
	}
	if constexpr (Materialize)
		return value;
	return nullptr;
}

template <bool Materialize = true, typename Remap> Json remapCompileTimeParameters(const Json &values, const Remap &remap) {
	Json result = Materialize ? Json::array() : Json(nullptr);
	for (const Json &entry : values) {
		Json mapped = remapInferenceValue<Materialize>(entry.at(1), remap);
		if constexpr (Materialize)
			result.push_back(Json::array({entry.at(0), std::move(mapped)}));
	}
	return result;
}

template <bool Materialize = true, typename Remap> Json remapInferenceParameters(const Json &parameters, const Remap &remap) {
	Json result = Materialize ? Json::object() : Json(nullptr);
	for (const char *field : {"types", "outputs", "constants"}) {
		Json values = Materialize ? Json::object() : Json(nullptr);
		for (const auto &[name, value] : parameters.at(field).items()) {
			Json mapped =
				std::string_view(field) == "constants" ? remapInferenceValue<Materialize>(value, remap) : Json(remap(value));
			if constexpr (Materialize)
				values[name] = std::move(mapped);
		}
		if constexpr (Materialize)
			result[field] = std::move(values);
	}
	if constexpr (Materialize)
		result["required_compile_time"] = parameters.at("required_compile_time");
	return result;
}

template <bool Materialize = true, typename Remap> Json remapInferenceStorageScope(const Json &scope, const Remap &remap) {
	if (scope.is_null())
		return nullptr;
	if (scope.contains("parent")) {
		Json parent = remapInferenceStorageScope<Materialize>(scope.at("parent"), remap);
		if constexpr (Materialize)
			return Json{{"parent", std::move(parent)}, {"site", scope.at("site")}, {"iteration", scope.at("iteration")}};
		return nullptr;
	}
	Json arguments = Materialize ? Json::array() : Json(nullptr);
	for (const Json &type : scope.at("argument_types")) {
		Json mapped = remap(type);
		if constexpr (Materialize)
			arguments.push_back(std::move(mapped));
	}
	Json constants = remapCompileTimeParameters<Materialize>(scope.at("compile_time_parameters"), remap);
	if constexpr (Materialize)
		return Json{
			{"owner", scope.at("owner")},
			{"compile_time_parameters", std::move(constants)},
			{"argument_types", std::move(arguments)}
		};
	return nullptr;
}

template <bool Materialize = true, typename Remap> Json remapInferenceProvenance(const Json &provenance, const Remap &remap) {
	Json targets = Materialize ? Json::array() : Json(nullptr);
	for (const Json &target : provenance.at("targets")) {
		Json scope = remapInferenceStorageScope<Materialize>(target.at(1), remap);
		if constexpr (Materialize)
			targets.push_back(Json::array({target.at(0), std::move(scope)}));
	}
	if constexpr (Materialize)
		return Json{
			{"targets", std::move(targets)},
			{"null", provenance.at("null")},
			{"unknown", provenance.at("unknown")},
			{"static", provenance.at("static")}
		};
	return nullptr;
}

template <bool Materialize = true, typename Remap> Json remapInferenceSummaryTypes(const Json &summary, const Remap &remap) {
	Json record = Materialize ? Json::object() : Json(nullptr);
	for (const auto &[field, value] : summary.items()) {
		Json mapped;
		if (field == "argument_types") {
			if constexpr (Materialize)
				mapped = Json::array();
			for (const Json &argument : value) {
				Json type = remap(argument);
				if constexpr (Materialize)
					mapped.push_back(std::move(type));
			}
		} else if (field == "compile_time_parameters")
			mapped = remapCompileTimeParameters<Materialize>(value, remap);
		else if (field == "parameters")
			mapped = remapInferenceParameters<Materialize>(value, remap);
		else if (field == "pure_values") {
			if constexpr (Materialize)
				mapped = Json::array();
			for (const Json &entry : value) {
				Json arguments = Materialize ? Json::array() : Json(nullptr);
				for (const Json &argument : entry.at(0)) {
					Json item = remapInferenceValue<Materialize>(argument, remap);
					if constexpr (Materialize)
						arguments.push_back(std::move(item));
				}
				Json result = remapInferenceValue<Materialize>(entry.at(1), remap);
				if constexpr (Materialize)
					mapped.push_back(Json::array({std::move(arguments), std::move(result)}));
			}
		} else if (field == "return_type")
			mapped = remap(value);
		else if (field == "return_provenance")
			mapped = remapInferenceProvenance<Materialize>(value, remap);
		else if (field == "global_effects") {
			Json effects = Materialize ? Json::object() : Json(nullptr);
			for (const auto &[name, provenance] : value.at("writes").items()) {
				Json item = remapInferenceProvenance<Materialize>(provenance, remap);
				if constexpr (Materialize)
					effects[name] = std::move(item);
			}
			Json constants = Materialize ? Json::object() : Json(nullptr);
			for (const auto &[name, constant] : value.at("constants").items()) {
				Json item = remapInferenceValue<Materialize>(constant, remap);
				if constexpr (Materialize)
					constants[name] = std::move(item);
			}
			Json escaped = remapInferenceProvenance<Materialize>(value.at("escaped"), remap);
			if constexpr (Materialize)
				mapped = Json{
					{"accessed", value.at("accessed")},
					{"writes", std::move(effects)},
					{"constants", std::move(constants)},
					{"taken", value.at("taken")},
					{"escaped", std::move(escaped)}
				};
		} else if constexpr (Materialize)
			mapped = value;
		if constexpr (Materialize)
			record[field] = std::move(mapped);
	}
	return record;
}

template <typename Visit> void forEachInferenceSummaryType(const Json &summary, const Visit &visit) {
	(void)remapInferenceSummaryTypes<false>(summary, [&](const Json &type) {
		visit(type);
		return nullptr;
	});
}
} // namespace dynlex::incremental
