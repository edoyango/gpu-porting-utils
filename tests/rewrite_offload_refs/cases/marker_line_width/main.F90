! The marker comment must not push a generated line past 120 characters (MOM6's style limit).
module m
  implicit none
  type :: grid_type
    real, allocatable :: mask2dCu(:), dxCu(:), Coriolis2Bu(:)
  end type grid_type
contains
  subroutine work(G, h)
    type(grid_type), intent(in) :: G
    real, intent(inout) :: h(:)
    integer :: i
    if (size(h) > 0) then
      if (size(h) > 1) then
        if (size(h) > 2) then
          do concurrent (i=1:size(h))
            h(i) = h(i) + G%mask2dCu(i) * G%Coriolis2Bu(i) + G%dxCu(i)
          enddo
        endif
      endif
    endif
  end subroutine work
end module m

program main
  use m
  implicit none
  type(grid_type) :: G
  real :: h(5)
  integer :: i
  allocate(G%mask2dCu(5), G%dxCu(5), G%Coriolis2Bu(5))
  do i=1,5 ; G%mask2dCu(i) = real(i) ; G%dxCu(i) = 0.5 ; G%Coriolis2Bu(i) = -0.25*real(i) ; enddo
  h(:) = 1.0
  call work(G, h)
  print '(5f9.4)', h
end program main
