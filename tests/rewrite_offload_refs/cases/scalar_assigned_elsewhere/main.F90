! A scalar component that one offloaded construct assigns and another reads.  On a device the
! first construct changes the device's copy of CS, and the host's copy is stale until it is
! updated; an associate name in the second construct would pass the stale host value.  So the
! tool must leave CS%total as written in both constructs, while CS%coef is still renamed.
module m
  implicit none
  type :: cs_type
    real :: total = 0.0
    real :: coef = 0.5
    real, allocatable :: w(:)
  end type cs_type
contains
  subroutine work(CS, h)
    type(cs_type), intent(inout) :: CS
    real, intent(inout) :: h(:)
    integer :: i
    !$omp target
    CS%total = 0.0
    do i=1,size(h)
      CS%total = CS%total + CS%w(i)
    enddo
    !$omp end target
    do concurrent (i=1:size(h))
      h(i) = h(i) + CS%coef * CS%w(i) / CS%total
    enddo
  end subroutine work
end module m

program main
  use m
  implicit none
  type(cs_type) :: CS
  real :: h(5)
  integer :: i
  allocate(CS%w(5))
  do i=1,5 ; CS%w(i) = real(i) ; enddo
  h(:) = 1.0
  call work(CS, h)
  print '(6f9.4)', h, CS%total
end program main
