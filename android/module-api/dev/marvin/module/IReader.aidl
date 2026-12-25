package dev.marvin.module;

import dev.marvin.module.IResult;

oneway interface IReader {
    void read(String name, IResult result);
}
