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
    associate (ar => G%area)
    do concurrent (j=1:4, i=1:6)
      a(i,j) = ar(i,j) + g%Mask2dT(i,j) * G%MASK2DT(i,j)
    enddo
    end associate
    do concurrent (j=1:4, i=1:6)
      block
        real :: t
        t = G%area(i,j)
        associate (q => G%mask2dT(i,j))
          a(i,j) = a(i,j) + t * q
        end associate
      end block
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
