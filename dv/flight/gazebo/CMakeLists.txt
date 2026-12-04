cmake_minimum_required(VERSION 3.22)
project(deadhorse_stallion_plant LANGUAGES CXX)
find_package(gz-sim8 REQUIRED)

add_library(stallion-plant SHARED stallion_system.cc)
target_compile_features(stallion-plant PRIVATE cxx_std_17)
target_link_libraries(stallion-plant PRIVATE gz-sim8::gz-sim8)

enable_testing()
add_executable(stallion-plant-check check_forces.cc)
target_compile_features(stallion-plant-check PRIVATE cxx_std_17)
target_link_libraries(stallion-plant-check PRIVATE gz-sim8::gz-sim8)
add_test(NAME stallion-forces COMMAND stallion-plant-check)

add_executable(stallion-world-check check_world.cc)
target_compile_features(stallion-world-check PRIVATE cxx_std_17)
target_link_libraries(stallion-world-check PRIVATE gz-sim8::gz-sim8)
foreach(scenario hover left-motor right-motor roll-positive roll-negative tail-left tail-right tilt jammed-tilt)
    add_test(NAME stallion-${scenario} COMMAND stallion-world-check
             "${CMAKE_CURRENT_SOURCE_DIR}/stallion.sdf" ${scenario})
    set_tests_properties(stallion-${scenario} PROPERTIES ENVIRONMENT
        "GZ_SIM_SYSTEM_PLUGIN_PATH=$<TARGET_FILE_DIR:stallion-plant>;GZ_PARTITION=stallion-ctest-${scenario}")
endforeach()
