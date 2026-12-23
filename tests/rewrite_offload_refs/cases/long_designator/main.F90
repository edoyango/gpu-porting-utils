module m
  implicit none

  type :: visc_type
    real :: minimum_mixing_length = 2.0
  end type visc_type
  type :: outer_type
    type(visc_type) :: bottom_boundary_layer
  end type outer_type
contains

  subroutine work(vertvisc_CS, x)
    type(outer_type), intent(in) :: vertvisc_CS
    real, intent(inout) :: x(:)
    integer :: i
    do concurrent (i=1:4)
      x(i) = vertvisc_CS%bottom_boundary_layer%minimum_mixing_length * real(i)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(outer_type) :: CS
  real :: x(4)

  call work(CS, x)
  print *, sum(x)
end program p
