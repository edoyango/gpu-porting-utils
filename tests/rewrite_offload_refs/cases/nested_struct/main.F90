module m
  implicit none

  type :: sub_type
    real :: fac = 3.0
    real, allocatable :: arr(:,:)
  end type sub_type
  type :: cs_type
    type(sub_type) :: sub
    real, allocatable :: out(:,:)
  end type cs_type
contains

  subroutine work(CS)
    type(cs_type), intent(inout) :: CS
    integer :: i, j
    do concurrent (j=1:3, i=1:5)
      CS%out(i,j) = CS%sub%fac * CS%sub%arr(i,j)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS

  allocate(CS%sub%arr(5,3), CS%out(5,3))
  CS%sub%arr = 2.0
  CS%sub%arr(2,3) = 7.0
  call work(CS)
  print *, sum(CS%out), CS%out(2,3)
end program p
