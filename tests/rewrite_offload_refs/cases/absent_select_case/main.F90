module m
  implicit none

  type :: obc_type
    integer :: offset = 2
    real, allocatable :: val(:)
  end type obc_type
contains

  subroutine work(OBC, use_obc, a, mask)
    type(obc_type), pointer :: OBC
    logical, intent(in) :: use_obc
    real, intent(inout) :: a(:)
    logical, intent(in) :: mask(:)
    integer :: i
    do concurrent (i=1:5)
      a(i) = real(i)
      select case (merge(1, 0, use_obc))
      case (1)
        a(i) = a(i) + OBC%val(i)
      case default
        a(i) = a(i) + 1.0
      end select
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(obc_type), pointer :: on => null(), off => null()
  real :: a(5)
  logical :: mask(5)

  mask = [.true., .false., .true., .false., .true.]
  allocate(on)
  allocate(on%val(5))
  on%val = 100.0
  call work(on, .true., a, mask)
  print *, sum(a)
  call work(off, .false., a, mask)
  print *, sum(a)
end program p
