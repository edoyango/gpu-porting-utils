! Scalar members passed whole to a subroutine called in the loop: one that the subroutine only
! reads is renamed; one that it may change is left as written, with every other use of it.
module m
  implicit none
  type :: cs_type
    real :: h_min = 0.5      ! read by limit()
    real :: last = 0.0       ! written by note()
    real, allocatable :: a(:)
  end type cs_type
contains
  pure subroutine limit(x, h_min, y)
    real, intent(in) :: x, h_min
    real, intent(out) :: y
    y = max(x, h_min)
  end subroutine limit

  pure subroutine note(x, last)
    real, intent(in) :: x
    real, intent(inout) :: last
    last = max(last, x)
  end subroutine note

  subroutine work(CS, b, n)
    type(cs_type), intent(inout) :: CS
    real, intent(inout) :: b(:)
    integer, intent(in) :: n
    integer :: i
    do i=1,n   ! an ordinary loop: note() changes CS%last on every pass
      call note(CS%a(i), CS%last)
    enddo
    do concurrent (i=1:n)
      call limit(CS%a(i), CS%h_min, b(i))
      b(i) = b(i) + CS%last
    enddo
    !$omp target   ! one thread, so that the running maximum in CS%last is well defined
    do i=1,n
      call note(b(i), CS%last)
      b(i) = b(i) + 0.5*CS%last + CS%a(i)
    enddo
    !$omp end target
  end subroutine work
end module m

program main
  use m
  implicit none
  type(cs_type) :: CS
  real :: b(6)
  integer :: i
  allocate(CS%a(6))
  do i=1,6 ; CS%a(i) = 0.25*real(i) ; enddo
  b(:) = 0.0
  call work(CS, b, 6)
  print '(a,2f12.4)', 'b, last ', sum(b), CS%last
end program main
