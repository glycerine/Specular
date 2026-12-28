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
