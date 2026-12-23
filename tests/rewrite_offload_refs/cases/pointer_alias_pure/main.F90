module m
  implicit none

  type :: cs_type
    real, pointer :: h(:) => null()
  end type cs_type
contains

  pure subroutine work(CS, a)
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: a(:)
    integer :: i
    do concurrent (i=1:5)
      a(i) = CS%h(i)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS
  real :: a(5)

  allocate(CS%h(5))
  CS%h = 3.0
  a = 0.0
  call work(CS, a)
  print *, sum(a)
end program p
