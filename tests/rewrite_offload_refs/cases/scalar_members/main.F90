module m
  implicit none

  type :: cs_type
    real :: coef = 2.5
    integer :: shift = 3
    logical :: flip = .true.
  end type cs_type
contains

  subroutine work(CS, a)
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: a(:)
    integer :: i
    do concurrent (i=1:8)
      if (CS%flip) then
        a(i) = a(i) * CS%coef + real(CS%shift)
      else
        a(i) = -a(i)
      endif
      if (CS%flip) a(i) = a(i) + 1.0
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS
  real :: a(8)

  a = 2.0
  call work(CS, a)
  CS%flip = .false.
  call work(CS, a(1:8))
  print *, sum(a)
end program p
