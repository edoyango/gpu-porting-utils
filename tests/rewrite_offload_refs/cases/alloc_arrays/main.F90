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

  subroutine work(G, h)
    type(grid_type), intent(inout) :: G
    real, intent(inout) :: h(:,:)
    integer :: i, j
    do concurrent (j=1:4, i=1:6)
      h(i,j) = h(i,j) + G%mask2dT(i,j) * G%area(i,j)
      G%area(i,j) = 2.0 * G%area(i,j)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(grid_type) :: G
  real :: h(6,4)

  call init_grid(G)
  h = 1.0
  call work(G, h)
  print *, sum(h), sum(G%area)
end program p
