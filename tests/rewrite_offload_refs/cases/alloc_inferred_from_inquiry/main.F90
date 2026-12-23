module m
  implicit none

  type :: cs_type
    logical :: use_opt = .false.
    real, allocatable :: opt(:,:), out(:,:)
  end type cs_type
contains

  subroutine init(CS, use_opt)
    type(cs_type), intent(inout) :: CS
    logical, intent(in) :: use_opt
    real, allocatable :: tmp(:,:)
    logical, allocatable :: was_set(:)
    CS%use_opt = use_opt
    if (use_opt) then
      allocate(tmp(4,3))
      tmp = 10.0
      call move_alloc(tmp, CS%opt)
    endif
    allocate(was_set(1), source=allocated(CS%opt))
    if (was_set(1) .neqv. use_opt) error stop 'bad init'
  end subroutine init

  subroutine work(CS, a)
    type(cs_type), intent(in) :: CS
    real, intent(inout) :: a(:,:)
    integer :: i, j
    do concurrent (j=1:3, i=1:4)
      a(i,j) = a(i,j) + 1.0
      if (CS%use_opt) a(i,j) = a(i,j) + CS%opt(i,j)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: on, off
  real :: a(4,3)

  call init(on, .true.)
  call init(off, .false.)
  a = 1.0
  call work(on, a)
  print *, sum(a)
  a = 1.0
  call work(off, a)
  print *, sum(a)
end program p
