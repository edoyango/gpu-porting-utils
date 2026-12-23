program main
  use bt
  implicit none
  type(grid_type) :: G
  type(bt_CS), target :: CS_a, CS_b
  type(bt_CS), pointer :: p
  real :: h(7)
  call init(G, CS_a, 7, .true.)
  call init(G2(), CS_b, 7, .false.)
  h(:) = 1.0
  call step(G, CS_a, h, 7)
  print '(a,7f9.4)', 'step    ', h
  p => CS_a
  call step2(G, p, h, 7, .true.)
  print '(a,7f9.4)', 'opt     ', h
  p => CS_b
  call step2(G, p, h, 7, .false.)
  print '(a,7f9.4)', 'no opt  ', h
  p => null()
  call step2(G, p, h, 7, .false.)
  print '(a,7f9.4)', 'null    ', h
contains
  function G2() result(g_new)
    type(grid_type), pointer :: g_new
    allocate(g_new)
  end function G2
end program main
