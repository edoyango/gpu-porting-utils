! The type is declared with the memory macros here ...
#include "MOM_memory.h"
module types
  implicit none
  type :: bt_CS
    real ALLOCABLE_, dimension(NIMEM_) :: frhat
    real, allocatable :: other(:)
  end type bt_CS
contains
  subroutine init(CS, split)
    type(bt_CS), intent(inout) :: CS
    logical, intent(in) :: split
    integer :: i
    allocate(CS%other(6), source=1.5)
    if (.not.split) return
    ALLOC_(CS%frhat(6))
    do i=1,6 ; CS%frhat(i) = 0.25*real(i) ; enddo
  end subroutine init
end module types
