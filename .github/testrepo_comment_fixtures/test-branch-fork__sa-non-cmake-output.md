## <p align="center"><b> :zap: SA non-CMake output :zap: </b></p>

<details> <summary> <b> :red_circle: cppcheck found 2 issues! Click here to see details. </b> </summary> <br>

------

 <b><i>Issue found in file</b></i> [JacobDTest/TestRepo/source.cpp](https://github.com/JacobDTest/TestRepo/blob/<SHA>/source.cpp#L2)
```c++
    int anotherUnused; <---- HERE
}

int main(int /*argc*/, char** argv){
    int unused = 0;
    return 0;

```

```diff
!Line: 2 - style: Unused variable: anotherUnused [unusedVariable]

```
 <br>



------

 <b><i>Issue found in file</b></i> [JacobDTest/TestRepo/source.cpp](https://github.com/JacobDTest/TestRepo/blob/<SHA>/source.cpp#L6)
```c++
    int unused = 0; <---- HERE
    return 0;
}

```

```diff
!Line: 6 - style: Variable 'unused' is assigned a value that is never used. [unreadVariable]

```
 <br>
 </details>

 ***
