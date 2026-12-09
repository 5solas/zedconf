cmake_minimum_required(VERSION 3.16)
project(demo C)
add_executable(demo src/main.c src/util.c src/net/net.c)
target_include_directories(demo PRIVATE include src)
