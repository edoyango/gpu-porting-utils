module types_mod
  implicit none
  type :: grid_type
    real, allocatable :: area(:)
  end type grid_type
  type(grid_type) :: global_grid
end module types_mod
