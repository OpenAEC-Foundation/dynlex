# Browser debug views

The Web IDE ships with a [default view](../src/web/compiler/debug-view.dl)
compiled once when building the browser SDK. The [debug library](../lib/debug.dl)
describes the types and values. The application does not import either file.

## Try it

Save this program as `main.dl`.

```dynlex
import lib/std.dl
set total to 0
loop 2 times:
    loop index from 1 through 3:
        add index to total
        print line total
print line total
```

Set a breakpoint on the indented `print line total` with F9. Press F5 to
debug, then F5 to continue to each breakpoint. Select `total` under Variables
to plot it. The six stops show 1, 3, 6, 7, 9 and 12 on one graph.
The inner loop initializes `index` again on each outer pass, so its graph
starts over at 1.

The vertical axis shows values and the horizontal axis shows loop iterations
in pause order. Nested labels such as `2/1` read from the outermost loop to
the innermost. The graph skips crowded labels but keeps each sample.
Move across the graph to highlight the nearest point with crosshairs
and read its value and loop iterations. Click or tap to pin the reading until
you select another point, click away or resume execution.

## Customize the display

Add a file named `debug-view.dl` at the project root. Keep `main.dl` as the
entry point. The following example changes the type description of one
variable. Its declaration and the values printed by the program stay the same.

```dynlex
import lib/debug.dl

to [show debug data for] {a pointer to a debug value:item}:
    if (item's name = "total") and (item's kind = "integer"):
        set item's description to the string form of "a running total"
    set item's plot to item's samples's length > 0

for each debug value item:
    show debug data for (the address of item)
```

The library prepares the standard display for each item. Set `item's value`
or `item's description` to a string, and set `item's plot` to choose which
numbers can be selected in the chart. The input also includes the variable
name, initialization flag, kind and a JSON layout with type-specific fields
such as `bits` and `signed`. Integers arrive as decimal strings so a label can
preserve every digit. Expanded children use the same view.

The chart keeps at most 16 samples per variable. A variable declared before
a loop keeps its history as nested loops restart. The combination of outer
and inner iteration numbers identifies a point. Multiple pauses within the
same iteration update its point. Continuing
past a breakpoint without stopping does not collect samples. The iteration
numbers still count every body entry. On a `loop while` condition, the
display shows the last completed iteration once the body has run.
Nonfinite numbers and integers outside
the exact JavaScript integer range are excluded from the chart.

## Execution and cost

Studio's Run supports Pause and uses the standard display if paused. Run
skips the project view. Debug compiles a custom view separately and reuses it
until its inputs change. The default view requires no project compilation.
At each pause the worker gives the view a fresh Wasm instance with a private
filesystem containing only the copied snapshot in `/input.json`. The library
writes one JSON array to standard output per batch. Avoid extra prints.
The view has no access to the paused program's memory. Its computation runs
on the execution worker, so expensive custom code can slow inspection.

To rebuild the default after changing the library, run `./scripts/build_web.sh`.
This refreshes the embedded library and the precompiled view together.
