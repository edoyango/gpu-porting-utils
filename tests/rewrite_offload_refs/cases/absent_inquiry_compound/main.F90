! A member that exists only in one mode, used under a condition that combines the inquiry with
! something that varies in the loop (the pattern of tv%SpV_avg in MOM_thickness_diffuse.F90).
module m
  implicit none
  type :: thermo_type
    real, allocatable :: SpV_avg(:,:)   ! allocated only in the non-Boussinesq mode
    real, allocatable :: T(:,:)
  end type thermo_type
contains
  subroutine init(tv, n, nz, nonBoussinesq)
    type(thermo_type), intent(inout) :: tv
    integer, intent(in) :: n, nz
    logical, intent(in) :: nonBoussinesq
    integer :: i, k
    allocate(tv%T(n,nz))
    do k=1,nz ; do i=1,n ; tv%T(i,k) = real(i) + 0.5*real(k) ; enddo ; enddo
    if (nonBoussinesq) then
      allocate(tv%SpV_avg(n,nz), source=0.25)
    endif
  end subroutine init

  subroutine work(tv, h, n, nz, nk_linear, find_work)
    type(thermo_type), intent(in) :: tv
    real, intent(inout) :: h(:,:)
    integer, intent(in) :: n, nz, nk_linear
    logical, intent(in) :: find_work
    integer :: i, k
    do concurrent (i=1:n)
      do k=nz,2,-1
        if (allocated(tv%SpV_avg) .and. (find_work .or. (k > nk_linear)) ) then
          h(i,k) = h(i,k) + tv%T(i,k) * tv%SpV_avg(i,k)
        else
          h(i,k) = h(i,k) + tv%T(i,k)
        endif
      enddo
    enddo
  end subroutine work
end module m

program main
  use m
  implicit none
  type(thermo_type) :: tv_b, tv_n
  real :: h(5,4)
  call init(tv_b, 5, 4, .false.)
  call init(tv_n, 5, 4, .true.)
  h(:,:) = 0.0
  call work(tv_b, h, 5, 4, 2, .false.)
  print '(a,f12.4)', 'Boussinesq     ', sum(h)
  call work(tv_n, h, 5, 4, 2, .false.)
  print '(a,f12.4)', 'non-Boussinesq ', sum(h)
  call work(tv_n, h, 5, 4, 2, .true.)
  print '(a,f12.4)', 'with work      ', sum(h)
end program main
