The example module exports two stateful components in [component.go](../../ivy/target/component.go).

* Slot accepts one of three colors only when empty and the color is nonzero.
  Put observes acceptance. Clear resets the slot. Repeated puts distinguish
  occupied from empty, and a depth of three includes put, clear, put.
* Switch starts off. Set returns the previous value and updates the state.
  Two calls exercise all pairs, including idempotent updates.

The instances are independent. Both adapters call their real Go methods
synchronously. All argument values in these two abstract domains are included.
