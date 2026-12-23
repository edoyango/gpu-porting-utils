! Pointer components are named through local pointers by default, and associated() of one inside the
! loop follows the alias.  The loops run with the pointers associated and not associated, on
! structures of pointers alone (tv), with allocatable components (visc) and nested (CS).
module m
  implicit none

  type :: ptrs_type
    real, pointer :: T(:,:) => null()
  end type ptrs_type
  type :: visc_type
    real, allocatable :: Ray(:)
    real, pointer :: Kv(:,:) => null()
    real, pointer :: Kv_Bu(:,:) => null()
  end type visc_type
  type :: cs_type
    type(visc_type) :: visc
    type(ptrs_type) :: tv
  end type cs_type
contains

  pure real function shifted(visc, i, j)
    type(visc_type), intent(in) :: visc
    integer, intent(in) :: i, j
    shifted = visc%Kv(i,j) + 1.0
  end function shifted

  subroutine work(visc, tv, CS, a)
    type(visc_type), intent(in) :: visc
    type(ptrs_type), intent(in) :: tv
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: a(0:4,3)
    real :: half
    integer :: i, j
    do concurrent (j=1:3, i=0:4)
      if (associated(visc%Kv)) then
        a(i,j) = a(i,j) + visc%Kv(i,j)
      endif
      if (associated(visc%Kv_Bu)) a(i,j) = a(i,j) + 2.0*visc%Kv_Bu(i,j)
    enddo
    do concurrent (j=1:3, i=0:4)
      a(i,j) = a(i,j) + tv%T(i,j) * CS%tv%T(i,j)
    enddo
    half = 0.5
    if (associated(visc%Kv)) then ; do concurrent (j=1:3, i=0:4)
      if (.not.allocated(visc%Ray)) a(i,j) = a(i,j) - visc%Kv(i,j) * half
    enddo ; endif
    if (associated(visc%Kv_Bu)) then ; do concurrent (j=1:3, i=0:4)
      a(i,j) = a(i,j) + shifted(visc, i, j) + visc%Kv_Bu(i,j)
    enddo ; endif
  end subroutine work
end module m

program p
  use m
  implicit none

  type(visc_type) :: visc
  type(ptrs_type) :: tv
  type(cs_type) :: CS
  real :: a(0:4,3)
  integer :: n

  allocate(tv%T(0:4,3), CS%tv%T(0:4,3))
  tv%T = 2.0 ; CS%tv%T = 3.0 ; a = 1.0
  do n=1,3
    if (n == 2) then ; allocate(visc%Kv(0:4,3)) ; visc%Kv = 5.0 ; visc%Kv(0,1) = 7.0 ; endif
    if (n == 3) then ; allocate(visc%Kv_Bu(0:4,3)) ; visc%Kv_Bu = 11.0 ; endif
    call work(visc, tv, CS, a)
    print *, n, sum(a), a(0,1), a(4,3)
  enddo
end program p
