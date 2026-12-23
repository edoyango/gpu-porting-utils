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

  subroutine work(G, a, total)
    type(grid_type), intent(in) :: G
    real, intent(inout) :: a(:,:)
    real, intent(out) :: total
    integer :: i, j
    real :: tmp
    do concurrent (j=G%jsc:G%jec, i=G%isc:G%iec, G%mask2dT(i,j) > 0.5) local(tmp)
      tmp = G%area(i,j)
      a(i,j) = tmp * 2.0
    enddo
    total = 0.0
    do concurrent (j=G%jsc:G%jec, i=G%isc:G%iec) reduce(+:total)
      total = total + G%area(i,j) * G%mask2dT(i,j)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(grid_type) :: G
  real :: a(6,4), total

  call init_grid(G)
  a = 1.0
  call work(G, a, total)
  print *, sum(a), total
end program p
