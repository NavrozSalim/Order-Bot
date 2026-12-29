from .amazon import Amazon


class AmazonAU(Amazon):
    name = "amazon_au"
    region = "au"
    base = "https://www.amazon.com.au"
    sets_postcode = True
    checks_product_id = False   # US only
    reuses_typed = False   # the AU laptop goes by keep_addresses only, as before
