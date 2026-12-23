submodule (bt) bt_s
  implicit none
contains
  ! the dummy arguments are declared only in the interface body of the module
  module procedure step
    integer :: i
    do concurrent (i=1:n)
      h(i) = h(i) + CS%coef * G%mask(i) * CS%w(i)
    enddo
    !$omp target teams loop
    do i=1,n
      h(i) = h(i) * module_scale + G%mask(i)
    enddo
  end procedure step

  ! the other form: the interface is repeated; CS is a pointer here, so it is tested
  module subroutine step2(G, CS, h, n, use_opt)
    type(grid_type), intent(in) :: G
    type(bt_CS), pointer :: CS
    integer, intent(in) :: n
    real, intent(inout) :: h(n)
    logical, intent(in) :: use_opt
    integer :: i
    do concurrent (i=1:n)
      if (use_opt) h(i) = h(i) + CS%opt(i) * G%mask(i)
    enddo
  end subroutine step2
end submodule bt_s
