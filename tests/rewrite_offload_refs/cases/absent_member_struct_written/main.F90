module m
  implicit none

  type :: sub_type
    real, allocatable :: opt(:)
  end type sub_type
  type :: cs_type
    logical :: use_opt = .false.
    real, allocatable :: out(:)
    type(sub_type), pointer :: sub => null()
  end type cs_type
contains

  subroutine init(CS, use_opt)
    type(cs_type), intent(inout) :: CS
    logical, intent(in) :: use_opt
    CS%use_opt = use_opt
    allocate(CS%out(4))
    if (use_opt) then
      allocate(CS%sub)
      allocate(CS%sub%opt(4))
      CS%sub%opt = 10.0
    endif
  end subroutine init

  subroutine work(CS)
    type(cs_type), intent(inout) :: CS
    integer :: i
    do concurrent (i=1:4)
      CS%out(i) = real(i)
      if (CS%use_opt) CS%out(i) = CS%out(i) + CS%sub%opt(i)
    enddo
  end subroutine work
end module m

program p
  use m
  implicit none

  type(cs_type) :: on, off

  call init(on, .true.)
  call init(off, .false.)
  call work(on)
  print *, sum(on%out)
  call work(off)
  print *, sum(off%out)
end program p
