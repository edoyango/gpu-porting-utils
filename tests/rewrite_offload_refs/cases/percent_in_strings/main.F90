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
    character(len=40) :: s1, s2
    ! G%m(i) in a comment before the loop
    do concurrent (i=1:6)
      ! G%w(i) inside the loop ; enddo
      a(i) = G%m(i)   ! G%m ; do concurrent
    enddo
    s1 = 'G%m(i) ; do concurrent (i=1:6) !'
    s2 = "50% of G%w &
          &and G%m"
    do concurrent (i=1:6)
      if (index('%!;&', '%') == 1) a(i) = a(i) + G%w(i)
    enddo
    print *, trim(s1), '|', trim(s2)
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
