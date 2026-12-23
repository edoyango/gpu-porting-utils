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
    !$omp target teams loop collapse(2) map(to: G%area) map(from: a)
    do j=1,4
      do i=1,6
        a(i,j) = G%area(i,j)
      enddo
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(grid_type) :: G
  real :: a(6,4)

  call init_grid(G)
  call work(G, a)
  print *, sum(a)
end program p
