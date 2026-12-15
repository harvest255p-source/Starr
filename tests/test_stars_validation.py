def validate_stars_payload(row,user_id,payload,currency,amount):
    return bool(row and row["user_id"]==user_id and row["payload"]==payload and row["status"]=="pending" and currency=="XTR" and row["amount"]==amount)

def test_stars_requires_exact_payload_user_currency_amount_and_pending():
    r={"user_id":4,"payload":"p1","status":"pending","amount":25}
    assert validate_stars_payload(r,4,"p1","XTR",25)
    assert not validate_stars_payload(r,5,"p1","XTR",25)
    assert not validate_stars_payload(r,4,"wrong","XTR",25)
    assert not validate_stars_payload(r,4,"p1","UZS",25)
    assert not validate_stars_payload(r,4,"p1","XTR",24)
