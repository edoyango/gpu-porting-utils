module m
  implicit none

  type :: tr_type
    real, allocatable :: t(:)
  end type tr_type
  type :: eos_type
    real :: rho0 = 1000.0
  contains
    procedure :: scale => eos_scale
  end type eos_type
  type :: cs_type
    type(eos_type) :: eos
    integer :: count = 0
    logical :: hit = .false.
    character(len=8) :: name = 'abc'
    real, allocatable :: a(:)
  end type cs_type
contains

  pure real function eos_scale(this, x)
    class(eos_type), intent(in) :: this
    real, intent(in) :: x
    eos_scale = this%rho0 * x
  end function eos_scale

  pure real function get_rho(e)
    type(eos_type), intent(in) :: e
    get_rho = e%rho0
  end function get_rho

  subroutine work(CS, Tr, m)
    type(cs_type), intent(inout) :: CS
    type(tr_type), intent(inout) :: Tr(:)
    integer, intent(in) :: m
    integer :: i
    do concurrent (i=1:4)
      Tr(m)%t(i) = real(i)
    enddo
    do concurrent (i=1:4)
      CS%a(i) = CS%eos%scale(real(i))
    enddo
    do concurrent (i=1:4)
      CS%a(i) = CS%a(i) + get_rho(CS%eos)
    enddo
    do concurrent (i=1:4)
      if (i == 2) CS%hit = .true.
      CS%a(i) = CS%a(i) + real(len_trim(CS%name))
    enddo
    !$omp target
    CS%count = 7
    !$omp loop
    do i=1,4
      CS%a(i) = CS%a(i) + real(CS%count)
    enddo
    !$omp end target
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: CS
  type(tr_type), allocatable :: Tr(:)

  allocate(CS%a(4), Tr(2)) ; allocate(Tr(1)%t(4), Tr(2)%t(4))
  Tr(1)%t = 0.0 ; Tr(2)%t = 0.0
  call work(CS, Tr, 2)
  print *, sum(CS%a), sum(Tr(1)%t), sum(Tr(2)%t), CS%count, CS%hit
end program p
