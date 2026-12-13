CXX = g++
CXXFLAGS = -std=c++20 -Wall -Wextra -lgmpxx -lgmp -O1 -fno-optimize-sibling-calls

SRC_DIR = algoritmo
BIN_DIR = bin

TARGETS = $(BIN_DIR)/selection_sort_iter $(BIN_DIR)/selection_sort_rec

.PHONY: all clean

all: $(TARGETS)

$(BIN_DIR)/%: $(SRC_DIR)/%.cc | $(BIN_DIR)
	$(CXX) $(CXXFLAGS) -o $@ $<

$(BIN_DIR):
	mkdir -p $(BIN_DIR)

clean:
	rm -rf $(BIN_DIR) random_generated_data