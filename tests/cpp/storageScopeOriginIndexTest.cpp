#include "compiler/storageScopeOriginIndex.h"
#include "compiler/variableStorageKey.h"
#include <cstdlib>
#include <iostream>
#include <map>
#include <memory>

static void check(bool result, const char *message) {
	if (!result) {
		std::cerr << message << '\n';
		std::exit(1);
	}
}

int main() {
	using Scopes = std::map<int, std::shared_ptr<const VariableStorageScope>>;
	Scopes scopes;
	StorageScopeOriginIndex<Scopes> index;
	auto shared = std::make_shared<VariableStorageScope>();
	auto other = std::make_shared<VariableStorageScope>();
	auto add = [&](int key, auto scope) {
		auto entry = scopes.emplace(key, std::move(scope)).first;
		index.add(entry);
		return entry;
	};
	auto high = add(9, shared);
	auto low = add(2, shared);
	add(6, other);
	check(*index.find(shared.get()) == 2, "logical aliases must select the first ordered origin");
	check(*index.find(other.get()) == 6, "unrelated scopes must retain their origins");
	check(index.remove(low), "an existing alias must be removed");
	scopes.erase(low);
	check(*index.find(shared.get()) == 9, "removing the first alias must retain the next origin");
	check(index.remove(high), "a refined origin must leave its previous key");
	auto node = scopes.extract(high);
	node.key() = 1;
	index.add(scopes.insert(std::move(node)).position);
	check(*index.find(shared.get()) == 1, "refinement must publish the new origin key");
	add(7, shared);
	check(index.eraseScope(scopes, shared.get()) == 2, "rollback must remove all aliases of its created scope");
	check(!index.find(shared.get()), "rollback must not retain a stale origin");
	check(scopes.size() == 1 && *index.find(other.get()) == 6, "rollback must preserve other scopes");
	auto replaced = scopes.find(6);
	replaced->second = shared;
	check(index.remove(other.get(), replaced), "scope replacement must remove its previous reverse entry");
	index.add(replaced);
	check(!index.find(other.get()) && *index.find(shared.get()) == 6, "replacement must publish only its current scope");
	index.add(replaced);
	check(index.rowsIndexed() == 6, "unchanged origins must not be reindexed");
	check(index.eraseScope(scopes, shared.get()) == 1, "replacement must remain removable");
	check(index.eraseScope(scopes, shared.get()) == 0, "rollback can encounter an already removed scope");
}
