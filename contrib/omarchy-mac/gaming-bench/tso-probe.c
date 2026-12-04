// SPDX-License-Identifier: MIT
// Is Apple hardware TSO usable? prctl(PR_GET/SET_MEM_MODEL) (arm64 memory model control, Asahi series).
#include <stdio.h>
#include <errno.h>
#include <string.h>
#include <sys/prctl.h>
#ifndef PR_GET_MEM_MODEL
#define PR_SET_MEM_MODEL 0x4d4d444c
#define PR_GET_MEM_MODEL 0x6d4d444c
#define PR_SET_MEM_MODEL_DEFAULT 0
#define PR_SET_MEM_MODEL_TSO 1
#endif
int main(void) {
  int r = prctl(PR_GET_MEM_MODEL, 0, 0, 0, 0);
  printf("GET before: %d (errno %s)\n", r, r < 0 ? strerror(errno) : "-");
  r = prctl(PR_SET_MEM_MODEL, PR_SET_MEM_MODEL_TSO, 0, 0, 0);
  printf("SET TSO: %d (errno %s)\n", r, r < 0 ? strerror(errno) : "-");
  r = prctl(PR_GET_MEM_MODEL, 0, 0, 0, 0);
  printf("GET after: %d (1 = TSO)\n", r);
  return 0;
}
