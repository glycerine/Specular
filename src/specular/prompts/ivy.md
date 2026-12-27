Read the target's Go module, public contracts, tests and implementation. Use
the modeling brief if present. Keep the source tree unchanged. Partition the
system at independently testable state and message boundaries. In coverage.md
list every component, its source locations, observable inputs and outputs,
environment assumptions, and the finite abstraction used. Explain any
unmodeled behavior. Do not silently omit a component or claim completeness
for an unbounded domain. If a component cannot be modeled, report the gap.

Write components.json in the output directory. Use one entry per component.
For example, {"slot":{"ExtPut":[[0,1,2]],"ExtClear":[]}} means a slot with
two exported actions. Use lower-case component IDs, digits, _ or - with a
leading letter. Give each argument a nonempty list of distinct integer
representatives. Encode booleans as 0 and 1 and enums by declaration order.
Include equality, boundary values, duplicate messages, failures, and relevant
just-inside and just-outside cases. The default mode enumerates their full product. Random mode uses these
same domains as hard constraints and samples input preferences.
Keep the square of the total number of calls per component within 4096 by
default. State all reductions explicitly.

In each <id>/model.ivy write standalone #lang ivy1.7. Model a deterministic
component contract independently of its implementation. Initialize every
state variable in after init. Export total input actions and use explicit
return values for rejection, observable state, messages and errors. Encode
environment events such as timer firings as explicit actions. Put safety
checks in executable assert statements inside actions. Do not use assume
or require to suppress failures. If explicitly targeting random-only testing,
put genuine environment preconditions in leading require statements, before
any effect or assertion. Explain these in coverage.md. Check target=gen
with Go Ivy and document that exhaustive mode requires total actions. Avoid native snippets, external imports,
havoc, and unbounded sorts. Generate with ivy2go target=class package=oracle
in a temporary directory and verify all Ext method names and signatures.
Every exported method must appear in components.json.

In each <id>/adapter.go use package oracle_test and implement
    func newComponent(t *testing.T) func(method string, args []int) []any
Construct a fresh instance of the real target per invocation. Import its
package via the target go.mod path. Dispatch each Ext method to that object.
Return []any of observed outputs in declaration order, []any{} for no output.
Never consult the oracle, hard-code expected answers or duplicate the model.
Simulate peers and storage in memory, synchronize responses inside the
synctest bubble, and shut down goroutines using t.Cleanup. Call t.Fatal
on unknown actions. Do not use external I/O, t.Skip, or real-time deadlines.
Use Pont with -onethread -tags synctest for builds and tests.
