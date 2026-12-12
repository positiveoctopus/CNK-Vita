cmake_minimum_required(VERSION 3.16)

if(NOT DEFINED CMAKE_TOOLCHAIN_FILE)
  if(DEFINED ENV{VITASDK})
    set(CMAKE_TOOLCHAIN_FILE "$ENV{VITASDK}/share/vita.toolchain.cmake" CACHE PATH "toolchain file")
  else()
    message(FATAL_ERROR "Please define VITASDK to point to your SDK path!")
  endif()
endif()

project(cnk_vita C CXX)
include("${VITASDK}/share/vita.cmake" REQUIRED)

set(VITA_APP_NAME "CNK Vita")
set(VITA_TITLEID  "CNKV00001")
set(VITA_VERSION  "00.01")

set(CMAKE_C_FLAGS   "${CMAKE_C_FLAGS} -std=gnu11 -g -Wall -fsigned-char")
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -std=gnu++20 -g -Wall -fsigned-char")
# The R5900 FPU is not IEEE; recompiled float code must not be fused or reassociated, so no -ffast-math.
set(CMAKE_C_FLAGS_RELEASE   "-O2 -DNDEBUG -ffp-contract=off")
set(CMAKE_CXX_FLAGS_RELEASE "-O2 -DNDEBUG -ffp-contract=off")

# 365 MiB main budget: the PS2's 32 MiB guest RAM plus recompiled code and GPU-side copies.
set(VITA_MKSFOEX_FLAGS "${VITA_MKSFOEX_FLAGS} -d ATTRIBUTE2=12")

add_executable(${PROJECT_NAME}
  src/main.c
  vita/vita_runtime.c
)
target_include_directories(${PROJECT_NAME} PRIVATE src)

target_link_libraries(${PROJECT_NAME}
  vita2d
  SceDisplay_stub SceGxm_stub SceSysmodule_stub SceCtrl_stub SceCommonDialog_stub
  ScePgf_stub SceAppUtil_stub ScePower_stub SceAppMgr_stub
  m
)

vita_create_self(${PROJECT_NAME}.self ${PROJECT_NAME})
vita_create_vpk(${PROJECT_NAME}.vpk ${VITA_TITLEID} ${PROJECT_NAME}.self
  VERSION ${VITA_VERSION}
  NAME ${VITA_APP_NAME}
  FILE sce_sys/icon0.png sce_sys/icon0.png
  FILE sce_sys/pic0.png sce_sys/pic0.png
  FILE sce_sys/livearea/contents/bg.png sce_sys/livearea/contents/bg.png
  FILE sce_sys/livearea/contents/startup.png sce_sys/livearea/contents/startup.png
  FILE sce_sys/livearea/contents/template.xml sce_sys/livearea/contents/template.xml
  # Never add game data, the game ELF, recompiled output or Sony modules here.
)
