program main
  use types
  use work_mod
  implicit none
  type(bt_CS) :: CS_on, CS_off
  real :: h(6)
  call init(CS_on, .true.)
  call init(CS_off, .false.)
  h(:) = 1.0
  call work(CS_on, h, .true.)
  print '(a,6f9.4)', 'split   ', h
  call work(CS_off, h, .false.)
  print '(a,6f9.4)', 'unsplit ', h
end program main
