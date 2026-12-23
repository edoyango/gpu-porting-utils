! ... and used here, in a file that does not include MOM_memory.h and so cannot tell a static
! build from a dynamic one.  No test of CS%frhat can be written, so the reference stays.
module work_mod
  use types, only : bt_CS
  implicit none
contains
  subroutine work(CS, h, use_cor)
    type(bt_CS), intent(in) :: CS
    real, intent(inout) :: h(:)
    logical, intent(in) :: use_cor
    integer :: i
    do concurrent (i=1:6)
      h(i) = h(i) + CS%other(i)
      if (use_cor) h(i) = h(i) + CS%frhat(i)
    enddo
  end subroutine work
end module work_mod
