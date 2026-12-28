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
Include equality, boundary values, duplicate messages, failures and relevant
just-inside and just-outside cases. Keep the square of the total number of
calls per component within 4096 by default. State all reductions explicitly.

Write <id>/model.lean using the Veil 2 DSL in the local checkout at
~/go/src/github.com/verse-lab/veil. Read its docs/DSL-Reference.md. Use
the following shape, with concrete finite action arguments and no module
parameters. Replace this example with the target's independent contract.

```lean
import Veil

veil module Component

individual held : Bool
individual accepted : Bool

#gen_state
after_init {
  held := false
  accepted := false
}
action put (c : Fin 3) {
  accepted := !held && c != 0
  if accepted then
    held := true
}
action clear {
  held := false
  accepted := false
}
invariant accepted → held
#gen_spec
#gen_executable

def input : Label → String × List Int
  | .put c => ("ExtPut", [c.val])
  | .clear => ("ExtClear", [])

def observe (l : Label) (s : State FieldConcreteType) : List Lean.Json :=
  match l with
  | .put _ => [Lean.toJson s.accepted]
  | .clear => []

end Component
```

Initialize all state, check safety using executable assert statements
and decidable invariant clauses, and use require only for genuine
environment restrictions. Model observable rejection as a return value.
Each label must have at most one outcome per state. Represent peer choices
and timer firings as explicit inputs. Avoid pick, axioms, sorry, native
code, IO, main, #eval and commands that run external tools in the model.

The runner uses #gen_spec and #gen_executable and calls the generated
initializer and NextAct. Define input as a one-to-one mapping of every
label to its Ext method and integer arguments in components.json. Use
Fin n or Bool for small finite domains. For sparse values, translate Fin
indices to the listed representatives. Define observe to project the
post-state onto a list of JSON return values in order. Store returned
values in the state during the action if needed. Never implement a second
transition function. Ensure decidability of Assumptions and Invariants on
the concrete state with empty theory {}. Leave the final end Component.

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
