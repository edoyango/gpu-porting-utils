! --constructs=do-concurrent: only the do concurrent loop is rewritten; the OpenMP target loop,
! and a do concurrent loop inside an OpenMP target construct, are left exactly as they are.
module m
  implicit none
  type :: cs_type
    real :: coef = 0.5
    real, allocatable :: w(:)
  end type cs_type
contains
  subroutine work(CS, h)
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: h(:)
    integer :: i
    do concurrent (i=1:size(h))
      h(i) = h(i) + CS%coef * CS%w(i)
    enddo
    !$omp target teams loop
    do i=1,size(h)
      h(i) = h(i) * CS%w(i)
    enddo
    !$omp target
    do concurrent (i=1:size(h))
      h(i) = h(i) - CS%coef
    enddo
    !$omp end target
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
  print '(5f9.4)', h
end program main
