! Members declared with the MOM6 memory macros.  In a dynamic-memory build ALLOCABLE_ is
! ", allocatable" and the arrays may be unallocated; in a static-memory build it is empty, the
! arrays always exist, and allocated() of them does not compile.  A test of such a member has to
! be hidden from the static build.  (The pattern of CS%frhatu in MOM_barotropic.F90.)
#include "MOM_memory.h"
module m
  implicit none
  type :: bt_CS
    logical :: split = .false.
    real ALLOCABLE_, dimension(NIMEM_) :: frhat
    real ALLOCABLE_, dimension(NIMEM_) :: eta_cor
    real, allocatable :: extra(:)
  end type bt_CS
contains
  subroutine init(CS, split, with_extra)
    type(bt_CS), intent(inout) :: CS
    logical, intent(in) :: split, with_extra
    integer :: i
    CS%split = split
    if (with_extra) allocate(CS%extra(6), source=0.5)
    if (.not.split) return
    ALLOC_(CS%frhat(6))
    ALLOC_(CS%eta_cor(6))
    do i=1,6
      CS%frhat(i) = 0.25*real(i)
      CS%eta_cor(i) = 2.0 - 0.125*real(i)
    enddo
  end subroutine init

  subroutine work(CS, h, use_cor, use_extra)
    type(bt_CS), intent(in) :: CS
    real, intent(inout) :: h(:)
    logical, intent(in) :: use_cor, use_extra
    integer :: i
    do concurrent (i=1:6)
      if (use_cor) h(i) = h(i) + CS%frhat(i) * CS%eta_cor(i)
    enddo
    do concurrent (i=1:6)
      if (use_extra) h(i) = h(i) + CS%extra(i)
      if (use_cor) h(i) = h(i) - CS%eta_cor(i)
    enddo
  end subroutine work
end module m

program main
  use m
  implicit none
  type(bt_CS) :: CS_on, CS_off
  real :: h(6)
  call init(CS_on, .true., .true.)
  call init(CS_off, .false., .false.)
  h(:) = 1.0
  call work(CS_on, h, .true., .true.)
  print '(a,6f9.4)', 'split   ', h
  call work(CS_off, h, .false., .false.)
  print '(a,6f9.4)', 'unsplit ', h
  call work(CS_on, h, .true., .false.)
  print '(a,6f9.4)', 'split 2 ', h
end program main
