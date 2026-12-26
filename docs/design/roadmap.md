# Roadmap

The project was planned in four stages. Status as of 2026-12-21.

## Stage 1: Storage — done

1. Design the storage schema.
2. Implement the storage schema in Python.

Result: [Database](../database.md) and [Storage layer](../development/storage-layer.md).

## Stage 2: Interface testing — done

3. Design a minimal web interface for viewing the stored data.
4. Implement the web interface.

## Stage 3: Porting — done, with manual work left

5. Implement tools to port a large, varied body of existing recipes to the unified storage.

Result: [Importing recipes](../guides/importing.md). PDFs and photos still need a run with Claude credentials, and the photographed Hungarian cookbook is marked for manual extraction.

## Stage 4: Interface finalization — mostly done

6. Design an extended web interface, with the ability to search, filter, and randomly select recipes fulfilling certain criteria.
7. Implement the extended interface.

Result: [Web interface](../interface.md). Search, filters, random order, creating and editing recipes, the list tabs and (since 2026-12-26) attachments are in place, on wide screens and (since 2026-12-21) on phones, following the `interface/` mockups' `_mobile` layouts.
