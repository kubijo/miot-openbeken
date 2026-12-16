// Bench diagnostics for network stalls; append with `just dev::openbeken::image <destination> tools/openbeken/netdiag.bat`.
NetDiag http 1
addRepeatingEvent 2 -1 NetDiag
addRepeatingEvent 15 -1 NetDiag tasks
