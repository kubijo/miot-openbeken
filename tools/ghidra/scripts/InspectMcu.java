// Export a raw Cortex-M image using its reset and interrupt vectors as entries.
// @category Xiaomi

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;
import ghidra.program.model.mem.Memory;
import java.io.IOException;
import java.io.PrintWriter;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

public class InspectMcu extends GhidraScript {
  @Override
  public void run() throws Exception {
    Path output = Path.of(getScriptArgs()[0]);
    Files.createDirectories(output);
    Memory memory = currentProgram.getMemory();
    memory.getBlocks()[0].setWrite(false);
    memory.getBlocks()[0].setExecute(true);
    Register thumb = currentProgram.getRegister("TMode");
    currentProgram.getProgramContext().setValue(
        thumb, memory.getMinAddress(), memory.getMaxAddress(), BigInteger.ONE);
    long base = memory.getMinAddress().getOffset();
    for (int index = 1; index < 43; ++index) {
      long vector =
          Integer.toUnsignedLong(memory.getInt(toAddr(base + index * 4)));
      if ((vector & 1) == 0 || vector == 0xFFFFFFFFL ||
          !memory.contains(toAddr(vector & ~1L))) {
        continue;
      }
      Address entry = toAddr(vector & ~1L);
      disassemble(entry);
      if (getFunctionAt(entry) == null) {
        createFunction(entry,
                       index == 1 ? "Reset_Handler" : "IRQ_vector_" + index);
      }
    }
    analyzeAll(currentProgram);
    try (PrintWriter writer = new PrintWriter(Files.newBufferedWriter(
             output.resolve("instructions.txt"), StandardCharsets.UTF_8))) {
      InstructionIterator instructions =
          currentProgram.getListing().getInstructions(true);
      while (instructions.hasNext()) {
        monitor.checkCancelled();
        Instruction instruction = instructions.next();
        writer.printf("%s  %s%n", instruction.getAddress(), instruction);
      }
      if (writer.checkError()) {
        throw new IOException("Could not write MCU instructions");
      }
    }
    DecompInterface renderer = new DecompInterface();
    renderer.openProgram(currentProgram);
    try (PrintWriter writer = new PrintWriter(Files.newBufferedWriter(
             output.resolve("functions.c"), StandardCharsets.UTF_8))) {
      FunctionIterator functions =
          currentProgram.getFunctionManager().getFunctions(true);
      int exported = 0;
      while (functions.hasNext()) {
        monitor.checkCancelled();
        Function function = functions.next();
        writer.printf("\n/* %s %s */\n", function.getEntryPoint(),
                      function.getName());
        DecompileResults result =
            renderer.decompileFunction(function, 15, monitor);
        if (result.decompileCompleted()) {
          writer.println(result.getDecompiledFunction().getC());
        } else {
          throw new IOException("Could not export " + function.getName() +
                                ": " + result.getErrorMessage());
        }
        exported++;
      }
      if (exported == 0 || writer.checkError()) {
        throw new IOException("MCU function export is empty or incomplete");
      }
    } finally {
      renderer.dispose();
    }
    monitor.checkCancelled();
    Files.writeString(output.resolve("complete.txt"),
                      "MCU code export complete\n");
    println("MCU code export complete: " + output);
  }
}
