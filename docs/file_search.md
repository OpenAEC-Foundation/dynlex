# Literal file content search

Terminal source automatically imports the search command:

```bash
./build/dynlex 'find files containing "L_NAME@_main(i" under "/home/jan"'
```

The command prints each matching file path once. It searches regular files in
the directory tree, including hidden files and binary data, and skips discovered
symbolic links and special entries such as FIFOs. Matching is case-sensitive and literal;
punctuation has no regular-expression meaning. An empty literal matches every
regular file, including empty files.

Exit status is `0` when files match, `1` when none match, and `2` when any part
of the search fails. Errors identify the affected path on standard error;
matches from readable files remain available on standard output. The command
finishes the search before printing its results. Result order follows directory
enumeration and is not sorted. Paths are printed verbatim, one per line.

## Library API

Import the library when writing a program:

```dynlex
import lib/file_search.dl

search the file at "notes.txt" for "example" and set found to it
if found succeeded:
    if found was found:
        print line found's offset
else:
    print line found's error message

search for "example" in files under "." and set result to it
loop index from 0 to result's matches' length:
    set match to the item at index in (result's matches)
    print line formatted "{match's path}: byte {match's offset}"
loop index from 0 to result's errors' length:
    set error to the item at index in (result's errors)
    print line formatted "{error's path}: {error's error message}"
print lines (result succeeded), result's files and result's bytes
free result
```

Both actions accept string values or C string literals for paths and search
text. They set the subject and do not print or exit the program.

`search the file at path for literal` requires a regular file and returns a
`file content search result` value. Check `succeeded` or `failed` before using
`was found` or `was absent`. `offset` is the zero-based byte offset of the first
match, or `-1` if no match is available. `bytes` counts the bytes read from the
file, including read-ahead in the matching chunk. A failed result has a nonempty
`error message`; a successful result has an empty message. Searching for an
empty literal opens the file and succeeds at offset zero without reading data.

`search for literal in files under path` requires a directory and returns an
owned pointer to a `file search result`:

- `matches`: a list of `file search match` values, each with `path` and `offset`.
- `errors`: a list of `file search error` values, each with `path` and `error message`.
- `files`: the number of regular files whose content search was attempted.
- `bytes`: the total bytes read across those searches.
- `succeeded` / `failed`: whether the error list is empty / nonempty.

The result retains partial matches when entries cannot be opened or read. A
directory enumeration error ends that directory's enumeration and is recorded;
already queued directories are still searched. Call `free result` once after
use to release the result and its lists. Copy match or error values before
freeing the result if they are needed afterward.

Files are read in 1 MiB chunks. The DynLex matcher uses a shared KMP prefix
table, supports literals larger than a chunk and matches across chunk
boundaries, and preserves embedded zero bytes. File offsets and byte counts
are 64-bit integers on every target. Traversal uses a pending-directory list instead of
recursive calls, with only one directory and one file stream open at a time.
Memory scales with the literal, pending directories, matches, errors, and
bounded read buffers, rather than the sizes of the files being searched.

Native programs search the host filesystem. Browser programs search the
runner's virtual filesystem; they cannot search the user's PC.
