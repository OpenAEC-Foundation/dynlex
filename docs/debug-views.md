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
    plot the history of item

for each debug value item:
    show debug data for (the address of item)
```

The library prepares the standard display for each item. Set `item's value`
or `item's description` to a string. Call `plot the history of item` for
numbers you want to graph. The input also includes the variable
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

## Drawing a custom view

The graph API in `lib/graph.dl` works in both applications and debug views.
Each item starts with an empty line graph. You can replace it with a column
graph or a free drawing. This example colors a selected array element
using a second variable from the paused frame.

```dynlex
import lib/debug.dl

to [show an array for] {a pointer to a debug value:item}:
    use a column graph to display item
    set values to the JSON member named "elements" in (item's data)
    set scan to the debug number named "scan" in item or -1
    loop index from 0 to values's length:
        set value to the JSON number at index index in values
        set ink to (graph ink 255 170 35) if (index = scan), else (graph ink 93 164 242)
        add value to graph (item's graph) labeled index describing "Array element" in ink

for each debug value item:
    if item's data has JSON member named "elements":
        show an array for (the address of item)
    else:
        plot the history of (the address of item)
```

In a project view, `item's data` is the current record and `item's variables`
is the batch of records. A frame's initialized numeric scalars expose
`number`. Numeric fixed arrays and vectors expose `elements` when they fit
the limits of 256 elements each and 1,024 elements per frame. Nonfinite
values and integers outside the safe JavaScript range are excluded from
these numeric fields. You can still expand an array in the inspector.
The optional `previous` record contains the previous pause's value and
available numeric fields for the same declaration in the same scope.
Expanding a child does not sample the program again.

Use `a graph drawing` for a blank canvas. Draw boxes, lines, dots and text
on it or on top of a plot. Coordinates run from 0 to 1 from the top left.
Dot radii are in pixels. A debug drawing accepts up to 2,048 points and
shapes combined. Use `graph ink 40 170 220` for RGB or -1 for the theme accent.
The debug library owns the graph and its contents.

On a column graph, mark a reference value and connect two columns by
zero-based index. These annotations follow the bar positions and value
scale when the panel changes size. A dashed rule and diamond identify the
reference. A line with two arrows identifies the pair. Each chart has room
for one of each. Use two different indices for the connector.

```dynlex
mark graph column 7 labeled "Pivot" in (graph ink 255 173 45) on (item's graph)
connect graph columns 1 and 7 labeled "Compare  2 < 4" in (graph ink 45 172 245) on (item's graph)
```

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
