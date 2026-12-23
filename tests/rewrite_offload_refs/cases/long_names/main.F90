module m
  implicit none

  type :: inner_parameterization_type
    real :: background_diapycnal_diffusivity_floor = 2.0
  end type inner_parameterization_type
  type :: outer_type
    type(inner_parameterization_type) :: internal_tide_mixing_parameters
  end type outer_type
contains

  subroutine work(vertical_mixing_CSp, x)
    type(outer_type), intent(in) :: vertical_mixing_CSp
    real, intent(inout) :: x(:)
    integer :: i
    do concurrent (i=1:4)
      x(i) = vertical_mixing_CSp%internal_tide_mixing_parameters% &
             background_diapycnal_diffusivity_floor * real(i)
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
