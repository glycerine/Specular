package oracle_test

import (
	"example.org/component"
	"testing"
)

func newComponent(t *testing.T) func(string, []int) []any {
	var s component.Switch
	return func(method string, args []int) []any {
		if method != "ExtChange" {
			panic(method)
		}
		return []any{s.Set(args[0] != 0)}
	}
}
