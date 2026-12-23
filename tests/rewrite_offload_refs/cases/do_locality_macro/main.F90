#define DO_LOCALITY(X) X
module m
  implicit none

  type :: grid_type
    integer :: isc = 1, iec = 6, jsc = 1, jec = 4
    real, allocatable :: mask2dT(:,:), area(:,:)
  end type grid_type
contains

  subroutine init_grid(G)
    type(grid_type), intent(inout) :: G
    integer :: i, j
    allocate(G%mask2dT(G%isc:G%iec,G%jsc:G%jec), G%area(G%isc:G%iec,G%jsc:G%jec))
    do j=G%jsc,G%jec ; do i=G%isc,G%iec
      G%mask2dT(i,j) = real(mod(i+j,2))
      G%area(i,j) = real(i + 10*j)
    enddo ; enddo
  end subroutine init_grid

  subroutine work(G, a)
    type(grid_type), intent(in) :: G
    real, intent(inout) :: a(:,:)
    integer :: i, j
    real :: tmp
    do concurrent (j=G%jsc:G%jec, i=G%isc:G%iec) DO_LOCALITY(local(tmp))
      tmp = G%area(i,j) + G%mask2dT(i,j)
      a(i,j) = tmp
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(grid_type) :: G
  real :: a(6,4)

  call init_grid(G)
  a = 0.0
  call work(G, a)
  print *, sum(a)
end program p
