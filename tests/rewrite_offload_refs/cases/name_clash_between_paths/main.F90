module m
  implicit none

  type :: sub_type
    real :: c = 3.0
  end type sub_type
  type :: cs_type
    real :: a_c = 100.0
    type(sub_type) :: a
  end type cs_type
contains

  subroutine work(CS, x)
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: x(:)
    integer :: i
    do concurrent (i=1:4)
      x(i) = CS%a_c - CS%a%c
    enddo
    do concurrent (i=1:4)
      x(i) = x(i) + 2.0*CS%a%c - CS%a_c
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS
  real :: x(4)

  call work(CS, x)
  print *, sum(x)
end program p
