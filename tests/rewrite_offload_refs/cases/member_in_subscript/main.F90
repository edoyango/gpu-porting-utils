module m
  implicit none

  type :: grid_type
    integer :: k = 2
    integer, allocatable :: idx(:)
  end type grid_type
  type :: tr_type
    real, allocatable :: t(:)
  end type tr_type
  type :: cs_type
    real, allocatable :: a(:)
  end type cs_type
contains

  subroutine work(G, CS, Tr)
    type(grid_type), intent(in) :: G
    type(cs_type), intent(inout) :: CS
    type(tr_type), intent(in) :: Tr(:)
    integer :: i
    do concurrent (i=1:4)
      CS%a(G%idx(i)) = real(i) + Tr(G%k)%t(G%idx(i))
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(grid_type) :: G
  type(cs_type) :: CS
  type(tr_type), allocatable :: Tr(:)

  allocate(G%idx(4), CS%a(4), Tr(2))
  G%idx = [4,3,2,1]
  allocate(Tr(1)%t(4), Tr(2)%t(4))
  Tr(1)%t = 0.0 ; Tr(2)%t = [10.0, 20.0, 30.0, 40.0]
  call work(G, CS, Tr)
  print *, CS%a
end program p
