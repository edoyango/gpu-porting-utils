module work_mod
  use types_mod, only : grid_type, global_grid
  implicit none
contains
  subroutine work(G, a)
    type(grid_type), intent(in) :: G
    real, intent(inout) :: a(:)
    integer :: i
    do concurrent (i=1:4)
      a(i) = G%area(i)
    enddo
    do concurrent (i=1:4)
      a(i) = a(i) + global_grid%area(i)
    enddo
  end subroutine work
end module work_mod
