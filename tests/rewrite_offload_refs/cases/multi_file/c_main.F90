program p
  use types_mod
  use work_mod
  implicit none
  type(grid_type) :: G
  real :: a(4)
  allocate(G%area(4), global_grid%area(4))
  G%area = 2.0 ; global_grid%area = 5.0
  call work(G, a)
  print *, sum(a)
end program p
