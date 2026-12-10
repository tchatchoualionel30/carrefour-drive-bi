for (const name of ["raw_orders", "raw_stocks", "raw_products"]) {
  declare({name, schema: dataform.projectConfig.vars.raw_dataset});
}
