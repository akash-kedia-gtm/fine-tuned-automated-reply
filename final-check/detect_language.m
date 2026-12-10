#import <Foundation/Foundation.h>
#import <NaturalLanguage/NaturalLanguage.h>
int main(void) {
    @autoreleasepool {
        NSData *input = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
        NSArray *texts = [NSJSONSerialization JSONObjectWithData:input options:0 error:NULL];
        if (![texts isKindOfClass:NSArray.class]) return 1;
        NLLanguageRecognizer *recognizer = [NLLanguageRecognizer new];
        NSMutableArray *out = [NSMutableArray new];
        for (NSString *s in texts) {
            [recognizer reset]; [recognizer processString:s];
            NSString *label = recognizer.dominantLanguage ?: @"unknown";
            NSNumber *score = [recognizer languageHypothesesWithMaximum:1][label] ?: @0;
            [out addObject:@[label,score]];
        }
        NSData *output = [NSJSONSerialization dataWithJSONObject:out options:0 error:NULL];
        [[NSFileHandle fileHandleWithStandardOutput] writeData:output];
    }
    return 0;
}
