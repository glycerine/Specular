package oracle_test

import (
	"example.org/component"
	"testing"
)

func newComponent(t *testing.T) func(string, []int) []any {
	var s component.Slot
	return func(method string, args []int) []any {
		switch method {
		case "ExtPut":
			return []any{s.Put(args[0])}
		case "ExtClear":
			s.Clear()
			return []any{}
		}
		panic(method)
	}
}
