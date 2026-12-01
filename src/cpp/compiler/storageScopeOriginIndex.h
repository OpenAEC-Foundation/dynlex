#pragma once
#include <cstddef>
#include <set>
#include <unordered_map>
#include <utility>

struct VariableStorageScope;

// Forward-map iterators remain stable until their origin is removed or refined.
// Logical scopes can have several origins; retain the forward map's first key.
template <class Map> class StorageScopeOriginIndex {
  public:
	using Iterator = typename Map::iterator;
	void add(Iterator origin) {
		if (origins[origin->second.get()].insert(origin).second)
			indexedRows++;
	}
	bool remove(Iterator origin) { return remove(origin->second.get(), origin); }
	bool remove(const VariableStorageScope *scope, Iterator origin) {
		auto found = origins.find(scope);
		if (found == origins.end() || !found->second.erase(origin))
			return false;
		if (found->second.empty())
			origins.erase(found);
		return true;
	}
	const typename Map::key_type *find(const VariableStorageScope *scope) const {
		auto found = origins.find(scope);
		return found == origins.end() ? nullptr : &(*found->second.begin())->first;
	}
	size_t eraseScope(Map &forward, const VariableStorageScope *scope) {
		auto found = origins.find(scope);
		if (found == origins.end())
			return 0;
		auto entries = std::move(found->second);
		origins.erase(found);
		auto owner = (*entries.begin())->second;
		for (Iterator entry : entries)
			forward.erase(entry);
		return entries.size();
	}
	size_t rowsIndexed() const { return indexedRows; }

  private:
	struct Before {
		bool operator()(Iterator left, Iterator right) const { return typename Map::key_compare{}(left->first, right->first); }
	};
	std::unordered_map<const VariableStorageScope *, std::set<Iterator, Before>> origins;
	size_t indexedRows = 0;
};
