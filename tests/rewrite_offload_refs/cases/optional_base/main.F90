module m
  implicit none

  type :: obc_type
    integer :: offset = 2
    real, allocatable :: val(:)
  end type obc_type
contains

  subroutine work(a, OBC)
    real, intent(inout) :: a(:)
    type(obc_type), optional, intent(in) :: OBC
    integer :: i
    logical :: have
    have = present(OBC)
    do concurrent (i=1:5)
      a(i) = real(i)
      if (have) a(i) = a(i) + OBC%val(i) + real(OBC%offset)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(obc_type) :: on
  real :: a(5)

  allocate(on%val(5))
  on%val = 100.0
  call work(a, on)
  print *, sum(a)
  call work(a)
  print *, sum(a)
end program p
