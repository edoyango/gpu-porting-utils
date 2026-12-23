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

  real function total_area(G) result(res)
    type(grid_type), intent(in) :: G
    real :: tmp(6,4)
    integer :: i, j
    do concurrent (j=1:4, i=1:6)
      tmp(i,j) = G%area(i,j)
    enddo
    res = sum(tmp)
  end function total_area

  subroutine host(G, a)
    type(grid_type), intent(in) :: G
    real, intent(inout) :: a(:,:)
    integer :: i, j
    do concurrent (j=1:4, i=1:6)
      a(i,j) = G%mask2dT(i,j)
    enddo
    call inner()
  contains
    subroutine inner()
      integer :: ii, jj
      do concurrent (jj=1:4, ii=1:6)
        a(ii,jj) = a(ii,jj) + G%area(ii,jj)
      enddo
    end subroutine inner
  end subroutine host
end module m

program p
  use m
  implicit none
  type(grid_type) :: G
  real :: a(6,4)
  call init_grid(G)
  call host(G, a)
  print *, sum(a), total_area(G)
end program p
