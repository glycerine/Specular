package component

type Slot struct{ full bool }

func (s *Slot) Put(color int) bool {
	if !s.full && color != 0 {
		s.full = true
		return true
	}
	return false
}
func (s *Slot) Clear() { s.full = false }

type Switch struct{ on bool }

func (s *Switch) Set(on bool) bool {
	old := s.on
	s.on = on
	return old
}
