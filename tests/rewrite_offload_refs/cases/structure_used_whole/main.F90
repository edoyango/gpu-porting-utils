! A construct that passes a structure itself to a procedure.  Its members are renamed as usual,
! but the structure is still a variable of the loop, and the report says so ("whole").  Not
! counted: the keyword in an argument list (CS=...), the base of a component reference, a
! structure named only in the limits of the do concurrent loop, and a name that is not a structure.
module m
  implicit none
  type :: grid_type
    integer :: is = 1, ie = 5
  end type grid_type
  type :: cs_type
    real :: coef = 0.5
    real, allocatable :: w(:)
  end type cs_type
contains
  pure function scaled(CS, x) result(y)
    type(cs_type), intent(in) :: CS
    real, intent(in) :: x
    real :: y
    y = CS%coef * x
  end function scaled
  subroutine work(G, CS, h)
    type(grid_type), intent(in) :: G
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: h(:)
    integer :: i
    do concurrent (i=G%is:G%ie)
      h(i) = h(i) + CS%w(i) * scaled(CS, h(i))
    enddo
    do concurrent (i=G%is:G%ie)
      h(i) = h(i) + scaled(CS=CS, x=CS%w(i))
    enddo
    do concurrent (i=G%is:G%ie)
      h(i) = h(i) * CS%coef
    enddo
  end subroutine work
end module m

program main
  use m
  implicit none
  type(grid_type) :: G
  type(cs_type) :: CS
  real :: h(5)
  integer :: i
  allocate(CS%w(5))
  do i=1,5 ; CS%w(i) = real(i) ; enddo
  h(:) = 1.0
  call work(G, CS, h)
  print '(5f10.4)', h
end program main
