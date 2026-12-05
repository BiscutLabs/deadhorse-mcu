cmake_minimum_required(VERSION 3.22)
project(deadhorse_unalaska_plant LANGUAGES CXX)
find_package(gz-sim8 REQUIRED)

add_library(stallion-plant SHARED stallion_system.cc)
target_compile_features(stallion-plant PRIVATE cxx_std_17)
target_link_libraries(stallion-plant PRIVATE gz-sim8::gz-sim8)
