! Separate module procedures: the interface is in the module, the body in a submodule.
! (The layout of MOM_barotropic_s.F90 on the amd-rocm-offload branch.)
module bt
  implicit none
  type :: grid_type
    real, allocatable :: mask(:)
  end type grid_type
  type :: bt_CS
    real :: coef = 0.0
    real, allocatable :: w(:)
    real, allocatable :: opt(:)
  end type bt_CS
  real :: module_scale = 2.0
  interface
    module subroutine step(G, CS, h, n)
      type(grid_type), intent(in) :: G
      type(bt_CS), intent(in) :: CS
      integer, intent(in) :: n
      real, intent(inout) :: h(n)
    end subroutine step
    module subroutine step2(G, CS, h, n, use_opt)
      type(grid_type), intent(in) :: G
      type(bt_CS), pointer :: CS
      integer, intent(in) :: n
      real, intent(inout) :: h(n)
      logical, intent(in) :: use_opt
    end subroutine step2
  end interface
contains
  subroutine init(G, CS, n, with_opt)
    type(grid_type), intent(inout) :: G
    type(bt_CS), intent(inout) :: CS
    integer, intent(in) :: n
    logical, intent(in) :: with_opt
    integer :: i
    allocate(G%mask(n), CS%w(n))
    do i=1,n ; G%mask(i) = real(mod(i,3)) ; CS%w(i) = 0.5*real(i) ; enddo
    CS%coef = 1.25
    if (with_opt) allocate(CS%opt(n), source=0.125)
  end subroutine init
end module bt
