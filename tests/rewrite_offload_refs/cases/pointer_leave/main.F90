module m
  implicit none

  type :: cs_type
    real, pointer :: h(:,:) => null()
    real(kind=8), dimension(:), pointer :: w => null()
    real, allocatable :: c(:)
  end type cs_type
contains

  subroutine work(CS)
    type(cs_type), intent(in) :: CS
    integer :: i, j
    do concurrent (j=lbound(CS%c,1):ubound(CS%c,1), i=0:4)
      CS%h(i,j) = CS%h(i,j) + CS%c(j) * real(CS%w(j))
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS

  allocate(CS%h(0:4,-1:1), CS%c(-1:1), CS%w(-1:1))
  CS%h = 1.0 ; CS%c = [1.0, 2.0, 3.0] ; CS%w = [5.0d0, 7.0d0, 11.0d0]
  call work(CS)
  print *, sum(CS%h), CS%h(0,-1), CS%h(4,1)
end program p
