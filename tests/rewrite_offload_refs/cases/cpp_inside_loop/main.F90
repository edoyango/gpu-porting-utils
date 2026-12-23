module m
  implicit none

  type :: cs_type
    real, allocatable :: a(:)
#ifdef HAVE_EXTRA
    real, allocatable :: extra(:)
#endif
  end type cs_type
contains

  subroutine work(CS)
    type(cs_type), intent(inout) :: CS
    integer :: i
    do concurrent (i=1:4)
      CS%a(i) = real(i)
#ifdef HAVE_EXTRA
      CS%a(i) = CS%a(i) + CS%extra(i)
#endif
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS

  allocate(CS%a(4))
  call work(CS)
  print *, sum(CS%a)
end program p
