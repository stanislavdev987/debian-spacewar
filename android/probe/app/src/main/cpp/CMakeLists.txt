cmake_minimum_required(VERSION 3.22.1)
project(Spacewar LANGUAGES CXX)
add_library(spacewarprobe SHARED probe.cpp)
target_link_libraries(spacewarprobe PRIVATE android)
