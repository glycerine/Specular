import Veil

veil module Component

individual enabled : Bool
individual previous : Bool

#gen_state

after_init {
  enabled := false
  previous := false
}

action change (v : Bool) {
  previous := enabled
  enabled := v
  assert enabled = v
}

#gen_spec
#gen_executable

def input : Label → String × List Int
  | .change v => ("ExtChange", [if v then 1 else 0])

def observe (_ : Label) (s : State FieldConcreteType) : List Lean.Json :=
  [Lean.toJson s.previous]

end Component
