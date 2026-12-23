module m
  implicit none

  type :: grid_type
    integer :: n = 6
    real, allocatable :: m(:), w(:)
  end type grid_type
contains

  subroutine init(G)
    type(grid_type), intent(inout) :: G
    integer :: i
    allocate(G%m(6), G%w(6))
    do i=1,6 ; G%m(i) = real(i) ; G%w(i) = real(i*i) ; enddo
  end subroutine init

  subroutine work(G, a, b, flag)
    type(grid_type), intent(in) :: G
    real, intent(inout) :: a(:), b(:,:,:)
    logical, intent(in) :: flag
    integer :: i, j, k
    do concurrent (j=1:4, &
                   i=1:6, G%m(i) > &
                          0.0)
      b(i,j,1) = G%  &
                 m(i) + G &
        ! a comment between continuation lines
        &%w(i)
      b(i,j,2) = G &
                 % w(i) - G% &
                 &m(i)
    enddo   ! trailing comment: 100% of G%m
    do concurrent (i=1:6)
      a(i) = G%m(i) + &  ! G%w is not meant here
             G%w(i)
    end do
  end subroutine work
end module m

program p
  use m
  implicit none

  type(grid_type) :: G
  real :: a(6), b(6,4,2)
  integer :: nz

  call init(G)
  a = 0.0 ; b = 0.0
  call work(G, a, b, .true.)
  print *, sum(a), sum(b), sum(a*[1,2,3,4,5,6])
end program p
